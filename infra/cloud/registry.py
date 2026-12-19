"""Build once, publish to ECR, then pull immutable digests on the runtime nodes.

AWS credentials stay on the operator machine. Only an ECR login password is sent
over SSH, on stdin, into a temporary Docker credential directory.
"""
import json
import os
from pathlib import Path
import shlex
import subprocess

from deploy import AWS, REMOTE, images_needed, log


LOCK = Path(os.environ.get("P4_IMAGE_LOCK", str(Path(__file__).parent / ".state/images.json")))
AUTH = "/tmp/vault-p4-ecr"


def aws(config, *args):
    result = subprocess.run([AWS, *args, "--profile", config["profile"], "--region", config["region"],
                             "--no-cli-pager", "--output", "json"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("ECR operation failed: " + result.stderr.strip())
    return json.loads(result.stdout)


def login(n, node, registry, config):
    result = subprocess.run([AWS, "ecr", "get-login-password", "--profile", config["profile"],
                             "--region", config["region"], "--no-cli-pager"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Cannot obtain ECR login password")
    n.ssh(node, f"install -d -m 700 {AUTH} && docker --config {AUTH} login --username AWS "
                f"--password-stdin {shlex.quote(registry)}", stdin=result.stdout, label="ECR login")


def build_publish(n, repositories, config):
    builder = n.topology["builder"]
    sha = n.ssh(builder, f"git -C {REMOTE} rev-parse HEAD").strip()
    dirty = n.ssh(builder, f"git -C {REMOTE} status --porcelain --untracked-files=no").strip()
    if dirty:
        raise RuntimeError("Application sources on the builder differ from the candidate commit")
    model = n.model()["services"]
    definitions = {}
    for service, spec in model.items():
        if "build" in spec:
            image = spec["image"]
            name = "minio" if image == "streaming-vod-minio" else image.removeprefix("streaming-local-")
            definitions[image] = (service, name)
    registry = next(iter(repositories.values())).split("/", 1)[0]
    login(n, builder, registry, config)
    manifest = {"source_sha": sha, "images": {}}
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    try:
        for image, (service, name) in sorted(definitions.items()):
            repository = repositories[name]
            target = repository + ":" + sha
            existing = aws(config, "ecr", "list-images", "--repository-name", "vault-tv/p4/" + name,
                           "--filter", "tagStatus=TAGGED")["imageIds"]
            digest = next((x["imageDigest"] for x in existing if x.get("imageTag") == sha), None)
            if digest is None:
                log(f"build {service}: {sha}")
                n.compose(builder, "--profile cold-spare build " + service, timeout=7200, label="build " + service)
                n.ssh(builder, f"docker tag {shlex.quote(image)} {shlex.quote(target)} && "
                              f"docker --config {AUTH} push {shlex.quote(target)}", timeout=1800, label="push " + name)
                details = aws(config, "ecr", "describe-images", "--repository-name", "vault-tv/p4/" + name,
                              "--image-ids", "imageTag=" + sha)["imageDetails"]
                digest = details[0]["imageDigest"]
            manifest["images"][image] = {"service": service, "tag": target, "digest": repository + "@" + digest}
            LOCK.write_text(json.dumps(manifest, indent=2) + "\n")
            log(f"published {name}: {digest}")
    finally:
        n.ssh(builder, f"rm -rf {AUTH}", label="remove ECR login", check=False)


def pull_images(n, config):
    manifest = json.loads(LOCK.read_text())
    model = n.model()["services"]
    plan = images_needed(n)
    registry = next(iter(manifest["images"].values()))["digest"].split("/", 1)[0]

    def pull(node):
        if not plan[node]:
            return "no application image"
        sha = n.ssh(node, f"git -C {REMOTE} rev-parse HEAD").strip()
        if sha != manifest["source_sha"]:
            raise RuntimeError(f"Image/source revision mismatch on {node}")
        login(n, node, registry, config)
        try:
            for service in plan[node]:
                image = model[service]["image"]
                digest = manifest["images"][image]["digest"]
                n.ssh(node, f"docker --config {AUTH} pull {shlex.quote(digest)} && "
                            f"docker tag {shlex.quote(digest)} {shlex.quote(image)}", timeout=1800, label="pull " + service)
        finally:
            n.ssh(node, f"rm -rf {AUTH}", label="remove ECR login", check=False)
        return ", ".join(plan[node])
    for node, result in n.each(pull).items():
        log(f"images {node}: {result}")
