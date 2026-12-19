#!/usr/bin/env python3
"""Prepare synthetic P3 fixtures only after the empty-dataset A1/A2 campaigns finish."""
import json
from pathlib import Path
import secrets
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/cloud"))
from deploy import HERE, Nodes
from client import Client, native_login

PRIVATE = HERE / ".state/fixture.json"


def save(value):
    PRIVATE.write_text(json.dumps(value, indent=2) + "\n")
    PRIVATE.chmod(0o600)


def prepare(n):
    base = "https://" + n.inventory["edge"]["public_ip"] + ":3445"
    fixture = json.loads(PRIVATE.read_text()) if PRIVATE.exists() else dict(
        baseUrl=base, prefix="p4b_" + secrets.token_hex(4) + "_", password=secrets.token_urlsafe(32), accounts=[], streams=[])
    if fixture["baseUrl"] != base:
        raise RuntimeError("Private fixture belongs to another installation")
    prefix, password = fixture["prefix"], fixture["password"]
    save(fixture)
    if not fixture["accounts"]:
        Client(base).call("/api/identity/registrations", "POST", {
        "handle": prefix + "000", "email": prefix + "000@example.test", "password": password},
        {"Idempotency-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, prefix + "register"))}, expected=(201,))
    assert prefix.replace("_", "").isalnum()
    # Existing P1/P3 fixture mechanism: copy only our own account's hash in Core's
    # transaction; create no Streaming/Chat/VOD state through foreign SQL.
    sql = f"""BEGIN;
INSERT INTO identity.accounts(user_id,email,normalized_email,handle,canonical_handle,password_hash,created_at_utc)
 SELECT 'usr_{prefix}'||lpad(n::text,3,'0'),'{prefix}'||lpad(n::text,3,'0')||'@example.test',
 '{prefix}'||lpad(n::text,3,'0')||'@example.test','{prefix}'||lpad(n::text,3,'0'),
 '{prefix}'||lpad(n::text,3,'0'),a.password_hash,now()
 FROM generate_series(1,99) n CROSS JOIN identity.accounts a WHERE a.handle='{prefix}000' ON CONFLICT (user_id) DO NOTHING;
INSERT INTO profile.profiles(user_id,display_name,bio,created_at_utc,updated_at_utc)
 SELECT user_id,'Persona prueba '||right(handle,3),'Fixture P4',now(),now() FROM identity.accounts
 WHERE handle ~ '^{prefix}' AND handle<>'{prefix}000' ON CONFLICT (user_id) DO NOTHING;
INSERT INTO channels.channels(channel_id,owner_user_id,description,created_at_utc,updated_at_utc)
 SELECT 'chn_{prefix}'||right(handle,3),user_id,'Fixture P4',now(),now() FROM identity.accounts
 WHERE handle ~ '^{prefix}' AND handle<>'{prefix}000' ON CONFLICT (channel_id) DO NOTHING;
SELECT json_agg(json_build_object('handle',a.handle,'userId',a.user_id,'channelId',c.channel_id) ORDER BY a.handle)
 FROM identity.accounts a JOIN channels.channels c ON c.owner_user_id=a.user_id WHERE a.handle ~ '^{prefix}';
COMMIT;"""
    output = n.ssh("core", "docker exec -i streaming-local-core-db-1 psql -X -qAt -v ON_ERROR_STOP=1 -U core -d core",
                   stdin=sql, label="owned Core fixture")
    accounts = json.loads(next(line for line in output.splitlines() if line.startswith('[')))
    if len(accounts) != 100:
        raise RuntimeError("Fixture did not create 100 complete synthetic accounts")
    previous = {a["userId"]: a for a in fixture["accounts"]}
    accounts = [dict(a, **({"accessToken": previous[a["userId"]]["accessToken"]} if previous.get(a["userId"], {}).get("accessToken") else {})) for a in accounts]
    fixture["accounts"] = accounts
    save(fixture)
    for account in accounts[:32]:
        if "accessToken" not in account:
            account["accessToken"] = native_login(base, account["handle"], password)
            save(fixture)
    owner = Client(base, accounts[0]["accessToken"])
    if "party" not in fixture:
        fixture["party"] = owner.call("/api/watch-parties", "POST", {"title": "Ensayo P4"},
                                      {"Idempotency-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, prefix + "party"))}, expected=(201,))
        save(fixture)
    follower = Client(base, accounts[31]["accessToken"])
    for account in accounts[:6]:
        follower.call("/api/channels/" + account["channelId"] + "/followers/me", "PUT",
                      headers={'Idempotency-Key':str(uuid.uuid5(uuid.NAMESPACE_URL,prefix+'follow-'+account['channelId']))},expected=(200,))
    catalog = Client(base).call("/api/taxonomy")
    for index, account in enumerate(accounts[:6]):
        if index < len(fixture["streams"]):
            continue
        client = Client(base)
        client.call('/api/identity/sessions','POST',{'login':account['handle'],'password':password})
        stream = client.call("/api/channels/" + account["channelId"] + "/streams", "POST", {
            "title": "Ensayo P4 " + str(index), "categoryId": catalog["categories"][index % len(catalog["categories"])]["id"],
            "tagIds": [catalog["tags"][index % len(catalog["tags"])]["id"]]},
            {"Idempotency-Key": str(uuid.uuid5(uuid.NAMESPACE_URL, prefix + "stream" + str(index)))}, expected=(201,))
        fixture["streams"].append({**stream, "handle": account["handle"], "channelId": account["channelId"]})
        save(fixture)
    save(fixture)
    return fixture


if __name__ == "__main__":
    n = Nodes(str(HERE / ".state/operator"), str(HERE / ".state/known_hosts"))
    f = prepare(n)
    print("Synthetic fixture ready:", len(f["accounts"]), "accounts;", len(f["streams"]), "stream configurations")
