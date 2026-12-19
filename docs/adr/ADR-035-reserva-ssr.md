# ADR-035 · Reserva fría de Web SSR

- Estado de la decisión: propuesta para revisión.
- Alcance: SPEC-16, SPEC-18 y SPEC-24. Perfil de ensayo de P4.

## Contexto

El perfil P4 de A1 entrega el HTML público por WAF, Caddy y el API Gateway. Al detener
el único Web SSR, las páginas dejan de responder aunque Catálogo y otras APIs sigan
disponibles. Web SSR renderiza cada solicitud. La sesión y los datos que necesita se
consultan por API, de modo que otra instancia puede recuperar el recorrido con la
misma cookie.

## Decisión

La instancia `web-spare` se prepara con la misma imagen y se deja detenida. Comparte
la red `presentation` y el nombre privado `gateway-api` para sus consultas. Tiene un certificado
propio firmado por la CA del perfil. Su listener de disponibilidad responde en privado.

Un controlador del anfitrión comprueba la instancia principal con un sondeo periódico.
Dos fallos consecutivos habilitan el arranque de la reserva bajo un bloqueo de operador.
Antes de seleccionarla, el controlador verifica el nombre TLS, la disponibilidad y una
página renderizada con datos del agregado. Los dos Gateways leen un selector privado,
reemplazado de forma atómica por el anfitrión. Solo pueden escoger uno de los dos
destinos HTTPS configurados. Un fallo de recuperación deja la selección anterior y
señala el estado para intervención. El retorno a la principal requiere comprobación
por el origen público antes de apagar la reserva.

## Opciones y consecuencias

Distribuir solicitudes entre dos SSR activos mantendría ambas instancias ocupadas y
mediría otro patrón. Arrancar la reserva fría añade una demora observable y evita
mantener otro proceso activo durante la operación nominal. La demostración cubre
un fallo de proceso en un mismo anfitrión. Ambos SSR dependen de las APIs privadas,
del anfitrión y del perímetro compartidos. El selector se aplica a solicitudes nuevas.

Los procedimientos y criterios están en [el laboratorio B3](../../labs/p4-b3/README.md).
