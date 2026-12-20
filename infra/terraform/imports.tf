# The catalog, schemas and volume were first created with the Python SDK
# (`ecblab dbx setup`, phase 2). Import blocks adopt them into Terraform state
# without recreating anything; after the first apply these blocks are no-ops.
import {
  to = databricks_catalog.lab
  id = var.catalog
}

import {
  for_each = var.schemas
  to       = databricks_schema.layer[each.key]
  id       = "${var.catalog}.${each.key}"
}

import {
  to = databricks_volume.landing
  id = "${var.catalog}.raw.landing"
}
