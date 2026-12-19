# Registrar: inscribes and withdraws only the Gateway group and reads its health.
service "gateway-api" {
  policy = "write"
}
node "consul" {
  policy = "read"
}
