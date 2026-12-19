# Costo y duración del entorno P4

Tarifas consultadas el 14 de diciembre de 2026, región us-east-2, Linux compartido
On Demand. La estimación no descuenta créditos ni gratuidad y no sustituye la factura.

| Recurso | Cálculo de seis horas | USD |
| --- | --- | ---: |
| 8 m7i-flex.large | 8 × 0,09576 × 6 | 4,60 |
| 480 GB EBS gp3 | 480 × 0,08 × 6/720 | 0,32 |
| 8 IPv4 públicas | 8 × 0,005 × 6 | 0,24 |
| Base | Cómputo, discos e IPv4 | **5,16** |

Se reserva un presupuesto de referencia de **USD 10 por sesión de seis horas** para
ECR y tráfico adicional. Las pruebas cloud usan direcciones privadas, en una sola
zona, sin NAT Gateway, EKS ni balanceadores AWS gestionados. Los espectadores por
Internet añaden transferencia; el presupuesto supone el ensayo y la demo del equipo,
no una audiencia pública ilimitada. Las imágenes se conservan para no recompilar.

Los USD 100 proporcionan margen para una sesión de seis horas bajo estas condiciones.
El saldo real y otros consumos de la cuenta deben contrastarse con Billing. Durante
esta preparación también existió un constructor temporal, ya retirado tras publicar
las imágenes; el primer intento de expansión dejó nodos vacíos que se retiraron.

Cada nodo programa una parada a las seis horas. power.py start vuelve a programarla
en cada sesión y comprueba servicios; power.py stop permite apagar antes. No es un
límite de facturación de AWS. Detenidas las máquinas, 480 GB de discos cuestan unos
USD 1,28/día y dos IP elásticas unos USD 0,24/día, además de ECR. Los discos se
conservan para arrancar mañana con datos, certificados y configuración.

Las tarifas y el tipo se conservan en [tarifas-aws.json](tarifas-aws.json). Fuentes:
[catálogo EC2 de AWS](https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ec2-ondemand-without-sec-sel/US%20East%20(Ohio)/Linux/index.json),
[EBS](https://aws.amazon.com/ebs/pricing/) y
[IPv4](https://aws.amazon.com/vpc/pricing/).
