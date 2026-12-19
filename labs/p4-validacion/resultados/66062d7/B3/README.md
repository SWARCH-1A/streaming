# B3 · reserva SSR · referencia del candidato

La corrida de tres rondas está en `p4-b3-79e8ef9a1b86/evidence.json`. Se ejecutó sobre el padre `8f49ae2a52a42009d8e69e27d91e63bfa7298d88`; la siguiente revisión `66062d7` solo ajustó la espera de validación pública de failback, que también se recorrió en B4.

La evidencia marca `dirty: true` por el ajuste local del probe TLS y la asignación IPAM temporal necesaria para el host Docker. El probe TLS lee la CA dentro del contenedor SSR objetivo porque Core no comparte la red `presentation`. Las subredes IPAM solo aislaron esta corrida.
