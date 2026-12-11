# Web SSR: reads the healthy instances of the Gateway group. No write, no other service.
service "gateway-api" {
  policy = "read"
}
node "consul" {
  policy = "read"
}
