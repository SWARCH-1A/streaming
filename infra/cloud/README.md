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
`check` imprime el commit desplegado, los orígenes del navegador y del móvil y la URL RTMPS. Si una
instancia no está en ejecución, todas las etapas se detienen, salvo `ssr`. Para un candidato nuevo se repite
`sync`, `build` y `up` con el commit o la rama correspondiente.

El estado privado (CA, certificados y credenciales) se genera una vez en el nodo `edge` con
`dev.py init`. Cada trabajador recibe por SSH solo los archivos que montan sus servicios y la CA pública.
En su `environment.env`, las credenciales de servicios que no ejecuta van reemplazadas; Compose necesita
las variables para interpretar el proyecto, pero no sus valores. La llave de la CA no sale de `edge`. La
actualización se hace en el lugar (`rsync --inplace`), sin reemplazar el directorio que montan los
contenedores, y conserva la selección de SSR vigente.
Cada nodo construye las imágenes de los servicios que ejecuta a partir del mismo commit.

Un nodo trabajador de Swarm solo resuelve una red overlay cuando ya tiene un contenedor en ella. Por eso `up`
deja en cada trabajador un contenedor inactivo `anchor-vault_<red>` por cada red que usan sus servicios. Cada
uno se une a una sola red, así que no conecta segmentos. El gestor no los necesita.

## Acceso

- Web y API: `https://<IP elástica de edge con guiones>.sslip.io:3445`, a través del WAF. La aplicación
  móvil usa la entrada móvil del mismo nombre en el puerto 3446 ([ADR-040](../../docs/adr/ADR-040-entrada-por-cliente.md)). El nombre
  `sslip.io` resuelve a la IP elástica sin registrar un dominio, y se conserva al recrear los nodos.
- Certificado público: si `~/vault-tv-p4/public/` tiene `fullchain.pem` y `privkey.pem` para ese nombre,
  el WAF los sirve y los clientes no instalan ninguna CA. Si no, sirve el certificado de la CA del
  proyecto y `check` guarda esa CA en `~/vault-tv-p4/ca.crt`. El WAF siempre verifica a Caddy con la CA
  del proyecto, así que la cadena interna no cambia. Para emitir el certificado con Let's Encrypt, abrir
  temporalmente el puerto 80 en el grupo de seguridad de `edge` y, en ese nodo:

  ```sh
  sudo docker run --rm -p 80:80 -v /opt/vault/letsencrypt:/etc/letsencrypt certbot/certbot certonly \
    --standalone --non-interactive --agree-tos --register-unsafely-without-email -d <nombre>.sslip.io
  ```

  Después se cierra el puerto 80 y se copian `fullchain.pem` y `privkey.pem` (0600) al equipo del operador.
  La llave privada no se versiona.
- RTMPS para OBS: `rtmps://<IP elástica de media con guiones>.sslip.io:11938/live` con la clave del Estudio.
- SSH: solo desde las direcciones de `admin_cidrs`, con `ssh -i ~/.ssh/vault-tv-p4 ubuntu@<IP pública>`.
  En cada nodo, `docker ps` muestra los servicios que ejecuta.
- B3: `deploy.py ssr --to spare|primary` conmuta los Gateways bajo supervisión. `deploy.py ssr --watch`
  sondea el SSR primario y activa la reserva tras dos fallos consecutivos. Las operaciones de `ssr` aceptan
  una instancia detenida: escriben el selector en los Gateways que responden y comprueban que la entrada
  pública vuelve a mostrar la página. Cuando la instancia regresa, se repite `ssr --to <rol>`.

## Costo y apagado

Siete `m7i-flex.large` cuestan cerca de 0,7 USD por hora mientras existen. Entre sesiones, quitar los
nodos y conservar las IP elásticas, el par de llaves y los grupos de seguridad:

```sh
terraform apply -var nodes_enabled=false   # elimina las instancias; las URL públicas se mantienen
terraform apply                            # las vuelve a crear
python3 infra/cloud/deploy.py all --ref <commit>
```

Recrear y desplegar toma unos 20 minutos, la mayor parte en construir las imágenes. Los datos de prueba
de las bases se pierden al quitar los nodos. Al terminar la entrega, `terraform destroy` elimina todo.
