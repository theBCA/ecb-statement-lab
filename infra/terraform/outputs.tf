output "landing_volume_path" {
  value = "/Volumes/${databricks_volume.landing.catalog_name}/${databricks_volume.landing.schema_name}/${databricks_volume.landing.name}"
}

output "schemas" {
  value = [for s in databricks_schema.layer : "${s.catalog_name}.${s.name}"]
}
