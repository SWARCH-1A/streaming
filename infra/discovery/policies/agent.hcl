# Consul server agent: keeps its own node in the catalog and syncs local registrations.
node "consul" {
  policy = "write"
}
service_prefix "" {
  policy = "read"
}
