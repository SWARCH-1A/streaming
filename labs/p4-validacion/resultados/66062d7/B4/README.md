# B4 · Service Discovery y reserva SSR · candidato

`p4-b4-2e0040e07431/evidence.json` registra tres rondas; baja/alta de Gateway, degradaciones del registro y la reserva fría completaron. El failback público del primario quedó verificado en 3,14 s.

La corrida empezó sobre `8f49ae2a52a42009d8e69e27d91e63bfa7298d88` con el parche de espera de failback que se confirmó después en `66062d7`. `dirty: true` señala el ajuste temporal del runner: probe TLS desde SSR y asignación IPAM aislada. Es un ensayo Docker local de un solo anfitrión, no una prueba multi-zona.
