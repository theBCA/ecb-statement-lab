variable "host" {
  description = "Workspace URL, e.g. https://dbc-xxxx.cloud.databricks.com"
  type        = string
}

variable "profile" {
  description = "Databricks CLI profile for local runs (null in CI, which uses env vars)"
  type        = string
  default     = null
}

variable "catalog" {
  description = "Unity Catalog name for the lakehouse"
  type        = string
  default     = "ecblab"
}

variable "schemas" {
  description = "Medallion layers plus the raw landing schema and the ops (data-quality) schema"
  type        = map(string)
  default = {
    raw    = "Landing volume with the immutable downloaded files"
    bronze = "Append-only copies of the landed files"
    silver = "Cleaned, deterministic rebuilds: statements, sentences, alignments, labels, market data"
    gold   = "Star schema and analysis marts"
    ops    = "Data-contract results history"
  }
}

variable "readers_group" {
  description = "Account group that gets read access to gold (null = no grant)"
  type        = string
  default     = null
}
