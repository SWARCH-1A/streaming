# Despliegue P4 en AWS (varios nodos EC2)

Este perfil distribuye la instalación integrada de `infra/local/dev.py` en varias instancias EC2.
La decisión y sus límites están en [ADR-039](../../docs/adr/ADR-039-despliegue-nube-ec2.md).

- `terraform/` crea las instancias, los grupos de seguridad y las IP elásticas de las entradas.
- `topology.json` asigna cada servicio de Compose a un nodo. Terraform y `deploy.py` leen el mismo archivo.
- `compose.cloud.yaml` convierte cada red de Compose en una red overlay de Docker Swarm con el mismo
  nombre lógico, el mismo aislamiento (`internal`) y el mismo direccionamiento.
- `deploy.py` se ejecuta en el equipo del operador y llega a los nodos por SSH.
- `state.py` se ejecuta en los nodos y completa el estado privado de `infra/p1/.state-local`.

## Requisitos

- Terraform 1.6 o superior y AWS CLI v2 con el perfil `vault-tv-terraform`, que asume el rol del equipo.
- Python 3.9 o superior en el equipo del operador.
- Una llave SSH propia, por ejemplo `ssh-keygen -t ed25519 -f ~/.ssh/vault-tv-p4`. La llave privada no sale de ese equipo.

## Crear la infraestructura

```sh
cd infra/cloud/terraform
cp terraform.tfvars.example terraform.tfvars   # llave pública y la IP desde la que se administra
terraform init
terraform apply
```

La cuenta usa el plan gratuito de AWS. Solo admite tipos elegibles para la capa gratuita y un cupo de
16 vCPU. Con `m7i-flex.large` (2 vCPU, 8 GB) caben ocho instancias. La topología usa siete y deja una
libre para un generador de carga. `terraform.tfvars` y el estado de Terraform no se versionan.

## Desplegar

```sh
python3 infra/cloud/deploy.py all --ref develop
```

Las etapas también se pueden ejecutar por separado: `sync`, `swarm`, `init`, `networks`, `state`,
`build`, `up` y `check`. Todas toleran repetirse. `sync` deja todos los nodos en el mismo commit;
`check` imprime el commit desplegado, el origen HTTPS y la URL RTMPS. Para un candidato nuevo se repite
`sync`, `build` y `up` con el commit o la rama correspondiente.

El estado privado (CA, certificados y credenciales) se genera una vez en el nodo `edge` con
`dev.py init` y se copia por SSH a los demás nodos. No pasa por el repositorio ni por la terminal.
Cada nodo construye las imágenes de los servicios que ejecuta a partir del mismo commit.

Un nodo trabajador de Swarm solo resuelve una red overlay cuando ya tiene un contenedor en ella. Por eso `up`
deja en cada trabajador un contenedor inactivo `anchor-vault_<red>` por cada red que usan sus servicios. Cada
uno se une a una sola red, así que no conecta segmentos. El gestor no los necesita.

## Acceso

- Web y API: `https://<DNS público de edge>:3445`, a través del WAF. `check` guarda la CA pública
  en `~/vault-tv-p4/ca.crt`. Cada cliente la instala igual que en el perfil LAN.
- RTMPS para OBS: `rtmps://<DNS público de media>:11938/live` con la clave que muestra el Estudio.
- SSH: solo desde las direcciones de `admin_cidrs`, con `ssh -i ~/.ssh/vault-tv-p4 ubuntu@<IP pública>`.
  En cada nodo, `docker ps` muestra los servicios que ejecuta.

## Costo y apagado

Siete `m7i-flex.large` cuestan cerca de 0,7 USD por hora mientras están encendidas. Entre sesiones se
detienen con `aws ec2 stop-instances` y se encienden con `start-instances`. Los volúmenes, el estado y
las IP elásticas de las entradas se conservan. Al terminar la entrega, `terraform destroy` elimina todo.
