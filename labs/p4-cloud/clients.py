"""Configure only Terraform-owned secondary source addresses on the AWS generator."""
import json
from run import GEN, WORK
from deploy import terraform_output


def configure(n):
    addresses=terraform_output('generator_client_ips')
    primary=n.inventory[GEN]['private_ip']
    if not addresses or addresses[0]!=primary:
        raise RuntimeError('Terraform client addresses do not match the dedicated generator')
    code=f"""import json,subprocess
from pathlib import Path
addresses={addresses!r}
route=json.loads(subprocess.check_output(['ip','-j','route','get',{n.inventory['edge']['private_ip']!r}],text=True))[0]
for address in addresses[1:]:
 subprocess.run(['sudo','ip','address','replace',address+'/32','dev',route['dev']],check=True)
Path({WORK + '/client-ips.json'!r}).write_text(json.dumps(addresses))
print(json.dumps({{'configured_client_addresses':len(addresses),'interface':route['dev']}}))
"""
    print(n.ssh(GEN,'python3 -',stdin=code),flush=True)
    return addresses
