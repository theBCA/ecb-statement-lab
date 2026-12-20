resource "databricks_catalog" "lab" {
  name    = var.catalog
  comment = "ECB statement lab: statements, LLM stance labels, euro rates reactions"
  properties = {
    project = "ecblab"
  }

  lifecycle {
    # The catalog was created without an explicit storage root; the workspace fills in
    # its default. Without this, Terraform plans a REPLACE (drop + create = data loss).
    ignore_changes = [storage_root]
    # A catalog holds every table: no plan may destroy it. Remove deliberately if ever needed.
    prevent_destroy = true
  }
}

resource "databricks_schema" "layer" {
  for_each     = var.schemas
  catalog_name = databricks_catalog.lab.name
  name         = each.key
  comment      = each.value
}

resource "databricks_volume" "landing" {
  catalog_name = databricks_catalog.lab.name
  schema_name  = databricks_schema.layer["raw"].name
  name         = "landing"
  volume_type  = "MANAGED"
  comment      = "Immutable landing zone (manifest + raw files); the pipeline only reads it"

  lifecycle {
    prevent_destroy = true
  }
}

# Read-only access for analysts / the portfolio team: they can query gold but not
# bronze/silver internals, and cannot write anywhere.
resource "databricks_grants" "gold_readers" {
  count  = var.readers_group == null ? 0 : 1
  schema = "${databricks_catalog.lab.name}.${databricks_schema.layer["gold"].name}"
  grant {
    principal  = var.readers_group
    privileges = ["USE_SCHEMA", "SELECT"]
  }
}

resource "databricks_grants" "catalog_readers" {
  count   = var.readers_group == null ? 0 : 1
  catalog = databricks_catalog.lab.name
  grant {
    principal  = var.readers_group
    privileges = ["USE_CATALOG"]
  }
}
