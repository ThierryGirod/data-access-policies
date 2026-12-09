# Databricks notebook source
# MAGIC %md
# MAGIC # Swiss Address Master – Databricks setup (policy-as-code edition)
# MAGIC
# MAGIC Builds the data product in Unity Catalog. **No consumer grants are made here.** Every consumer grant
# MAGIC comes from an approved ODRL agreement in the policy repository, applied by OpenTofu.
# MAGIC
# MAGIC | Schema | Object | Output port? | Purpose |
# MAGIC |---|---|---|---|
# MAGIC | raw | `address_feed`, `customer_feed` | – | Messy source feeds |
# MAGIC | curated | `addresses` | input port | Standardised, de-duplicated addresses |
# MAGIC | curated | `customer_address_pii` | – | Customer ↔ address with clear-text personal data (never granted directly) |
# MAGIC | **product** | **`swiss_address_master`** (table) | ✅ | Non-personal address master |
# MAGIC | **product** | **`customer_address_link`** (view) | ✅ | Customer ↔ address, personal data **masked** in the view |
# MAGIC | **product_pii** | **`customer_address_link_full`** (view) | ✅ restricted | Same rows, personal data in clear text – only for approved *FullAccess* |
# MAGIC
# MAGIC Masking uses plain views, so it works on every compute type and is enforced through ordinary `SELECT` grants:
# MAGIC *Masked* access = `SELECT` on `product.*`; *FullAccess* adds `SELECT` on `product_pii.*`.
# MAGIC Views run with their owner's rights, so consumers never need access to `curated`.
# MAGIC
# MAGIC All data is **synthetic**. Municipality names, postcodes and BFS numbers are real; streets, people and coordinates are generated.

# COMMAND ----------

dbutils.widgets.text("catalog", "addr_dev", "Catalog (addr_dev, addr_int or addr_prod)")
dbutils.widgets.text("n_addresses", "5000", "Number of addresses")
dbutils.widgets.text("n_customers", "2000", "Number of customers")
dbutils.widgets.text("om_ingestion_principal", "", "OpenMetadata ingestion user/SP (optional)")

CATALOG = dbutils.widgets.get("catalog")
N_ADDR = int(dbutils.widgets.get("n_addresses"))
N_CUST = int(dbutils.widgets.get("n_customers"))

# COMMAND ----------

# Use a catalog that already exists (needed when the metastore has no storage root: create it with
# MANAGED LOCATION 'abfss://...' and make the job's identity its owner). Otherwise try to create it.
try:
    spark.sql(f"USE CATALOG {CATALOG}")
except Exception:
    me = spark.sql("SELECT current_user()").first()[0]
    try:
        spark.sql(f"CREATE CATALOG {CATALOG} COMMENT 'Demo: Swiss address data product, access managed as code'")
    except Exception as e:
        raise RuntimeError(
            f"Catalog {CATALOG} is not usable by {me}: it doesn't exist, isn't bound to this workspace, or {me} "
            f"has no USE CATALOG on it – and creating it failed. Create it with a MANAGED LOCATION and make {me} "
            f"its owner (SETUP-PROD-DEMO.md, steps 2.3–2.9)."
        ) from e
for schema, comment in [
    ("raw", "Landing zone for address and customer feeds"),
    ("curated", "Standardised data – internal to the data product, never granted to consumers"),
    ("product", "Output ports of data product Swiss Address Master (personal data masked)"),
    ("product_pii", "Restricted output port: personal data in clear text, FullAccess agreements only"),
]:
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{schema} COMMENT '{comment}'")

# COMMAND ----------

# MAGIC %md ## 1. Generate synthetic raw feeds

# COMMAND ----------

import random
from datetime import date, timedelta

random.seed(42)

# (locality, postcode, BFS municipality number, canton, lat, lon, language)
LOCALITIES = [
    ("Zürich", "8001", 261, "ZH", 47.3717, 8.5423, "de"),
    ("Winterthur", "8400", 230, "ZH", 47.4988, 8.7237, "de"),
    ("Bern", "3011", 351, "BE", 46.9480, 7.4474, "de"),
    ("Basel", "4051", 2701, "BS", 47.5596, 7.5886, "de"),
    ("Luzern", "6003", 1061, "LU", 47.0502, 8.3093, "de"),
    ("St. Gallen", "9000", 3203, "SG", 47.4245, 9.3767, "de"),
    ("Zug", "6300", 1711, "ZG", 47.1662, 8.5155, "de"),
    ("Aarau", "5000", 4001, "AG", 47.3925, 8.0444, "de"),
    ("Chur", "7000", 3901, "GR", 46.8508, 9.5320, "de"),
    ("Lausanne", "1003", 5586, "VD", 46.5197, 6.6323, "fr"),
    ("Genève", "1204", 6621, "GE", 46.2044, 6.1432, "fr"),
    ("Fribourg", "1700", 2196, "FR", 46.8065, 7.1620, "fr"),
    ("Neuchâtel", "2000", 6458, "NE", 46.9900, 6.9293, "fr"),
    ("Sion", "1950", 6266, "VS", 46.2331, 7.3606, "fr"),
    ("Lugano", "6900", 5192, "TI", 46.0037, 8.9511, "it"),
]
STREETS = {
    "de": ["Bahnhofstrasse", "Hauptstrasse", "Dorfstrasse", "Seestrasse", "Kirchweg", "Schulstrasse", "Gartenstrasse", "Industriestrasse"],
    "fr": ["Rue de la Gare", "Avenue de la Gare", "Rue du Lac", "Chemin des Vignes", "Rue du Marché", "Route de Berne"],
    "it": ["Via Cantonale", "Via San Gottardo", "Via Nassa", "Via Lugano", "Corso Elvezia"],
}
FIRST = ["Anna", "Luca", "Sofia", "Noah", "Mia", "Leon", "Emma", "Elias", "Lea", "Gabriel", "Chiara", "Matteo", "Julie", "Louis", "Nina", "David"]
LAST = ["Müller", "Meier", "Schmid", "Keller", "Weber", "Huber", "Rochat", "Favre", "Bianchi", "Rossi", "Fischer", "Brunner", "Baumann", "Gerber"]


def messy(street: str) -> str:
    """Introduce typical feed defects the curated layer has to fix."""
    r = random.random()
    if r < 0.15:
        return street.replace("strasse", "str.")
    if r < 0.25:
        return street.lower()
    if r < 0.32:
        return "  " + street.upper() + " "
    return street


addresses = []
for i in range(N_ADDR):
    loc, plz, bfs, canton, lat, lon, lang = random.choice(LOCALITIES)
    street = random.choice(STREETS[lang])
    addresses.append(
        dict(
            source_record_id=f"SRC-{i:06d}",
            egid=str(190000000 + random.randint(0, 9_999_999)),  # building id look-alike
            street=messy(street),
            house_number=str(random.randint(1, 180)) + (random.choice(["", "", "", "a", "b"])),
            postal_code=None if random.random() < 0.03 else plz,
            locality=loc if random.random() > 0.05 else loc.upper(),
            canton=canton,
            bfs_nr=bfs,
            latitude=round(lat + random.uniform(-0.02, 0.02), 6),
            longitude=round(lon + random.uniform(-0.03, 0.03), 6),
            ingested_at=str(date(2026, 1, 1) + timedelta(days=random.randint(0, 330))),
        )
    )
# ~4 % duplicates, as in real feeds
addresses += [dict(a, source_record_id=a["source_record_id"] + "-DUP") for a in random.sample(addresses, int(N_ADDR * 0.04))]

customers = []
for i in range(N_CUST):
    fn, ln = random.choice(FIRST), random.choice(LAST)
    customers.append(
        dict(
            customer_id=f"C{i:07d}",
            full_name=f"{fn} {ln}",
            email=f"{fn}.{ln}{i}@example.ch".lower().replace("ü", "ue"),
            phone=f"+41 7{random.randint(5, 9)} {random.randint(100, 999)} {random.randint(10, 99)} {random.randint(10, 99)}",
            date_of_birth=str(date(1950, 1, 1) + timedelta(days=random.randint(0, 20000))),
            source_record_id=random.choice(addresses)["source_record_id"],
            address_type=random.choice(["RESIDENTIAL", "RESIDENTIAL", "BILLING", "DELIVERY"]),
        )
    )

spark.createDataFrame(addresses).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{CATALOG}.raw.address_feed")
spark.createDataFrame(customers).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{CATALOG}.raw.customer_feed")
print(f"raw.address_feed: {len(addresses)} rows, raw.customer_feed: {len(customers)} rows")

# COMMAND ----------

# MAGIC %md ## 2. Curated layer – standardise and de-duplicate
# MAGIC Built with SQL `CREATE TABLE AS SELECT`, so Unity Catalog records table and column lineage that OpenMetadata ingests.

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE {CATALOG}.curated.addresses
COMMENT 'Standardised Swiss addresses: trimmed, casing fixed, abbreviations expanded, duplicates removed.'
AS
WITH cleaned AS (
  SELECT
    egid,
    initcap(regexp_replace(trim(street), '(?i)str\\\\.$', 'strasse'))       AS street,
    lower(trim(house_number))                                               AS house_number,
    postal_code,
    initcap(lower(trim(locality)))                                          AS locality,
    canton,
    bfs_nr,
    latitude,
    longitude,
    to_date(ingested_at)                                                    AS valid_from,
    source_record_id,
    row_number() OVER (PARTITION BY egid, lower(trim(street)), lower(trim(house_number))
                       ORDER BY ingested_at DESC)                           AS rn
  FROM {CATALOG}.raw.address_feed
)
SELECT
  sha2(concat_ws('|', egid, street, house_number), 256)                     AS address_id,
  egid, street, house_number, postal_code, locality, canton, bfs_nr,
  latitude, longitude, valid_from, source_record_id,
  (CASE WHEN postal_code IS NULL THEN 0 ELSE 40 END
   + CASE WHEN latitude IS NULL THEN 0 ELSE 30 END
   + CASE WHEN house_number RLIKE '^[0-9]+[a-z]?$' THEN 30 ELSE 10 END)    AS quality_score
FROM cleaned
WHERE rn = 1
""")

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE {CATALOG}.curated.customer_address_pii
COMMENT 'Customer ↔ address link with clear-text personal data. Internal – exposed only through product views.'
AS SELECT
  c.customer_id, c.full_name, c.email, c.phone, to_date(c.date_of_birth) AS date_of_birth,
  a.address_id, c.address_type, a.postal_code, a.locality, a.canton,
  current_timestamp() AS verified_at
FROM {CATALOG}.raw.customer_feed c
JOIN {CATALOG}.raw.address_feed r ON c.source_record_id = r.source_record_id
JOIN {CATALOG}.curated.addresses a ON a.egid = r.egid
                                   AND lower(a.house_number) = lower(trim(r.house_number))
""")

# COMMAND ----------

# MAGIC %md ## 3. Output ports

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE {CATALOG}.product.swiss_address_master
COMMENT 'Swiss Address Master – one row per standardised postal address. Non-personal data. Refreshed daily.'
AS SELECT
  address_id, egid, street, house_number, postal_code, locality,
  bfs_nr AS municipality_bfs_nr, canton, latitude, longitude, valid_from, quality_score
FROM {CATALOG}.curated.addresses
""")

spark.sql(f"""
CREATE OR REPLACE VIEW {CATALOG}.product.customer_address_link (
  customer_id, full_name COMMENT 'Masked: first letter + ***', email COMMENT 'Masked: first letter + ***',
  phone COMMENT 'Masked: country code only', birth_year COMMENT 'Generalised from date of birth',
  address_id, address_type, postal_code, locality, canton, verified_at
)
COMMENT 'Customer ↔ address link with personal data masked. Granted for Masked and FullAccess agreements.'
AS SELECT
  customer_id,
  concat(left(full_name, 1), '***'),
  concat(left(email, 1), '***'),
  concat(left(phone, 3), ' *** ** **'),
  year(date_of_birth),
  address_id, address_type, postal_code, locality, canton, verified_at
FROM {CATALOG}.curated.customer_address_pii
""")

spark.sql(f"""
CREATE OR REPLACE VIEW {CATALOG}.product_pii.customer_address_link_full
COMMENT 'Customer ↔ address link with clear-text personal data (nDSG/GDPR). Granted only for approved FullAccess agreements, time-boxed.'
AS SELECT * FROM {CATALOG}.curated.customer_address_pii
""")

column_comments = {
    "product.swiss_address_master": {
        "address_id": "Stable surrogate key (SHA-256 of EGID, street, house number).",
        "egid": "Federal building identifier (EGID) look-alike.",
        "municipality_bfs_nr": "Official BFS municipality number.",
        "quality_score": "0–100 completeness and validity score.",
    },
    "curated.customer_address_pii": {
        "full_name": "PII – customer name.",
        "email": "PII – e-mail address.",
        "phone": "PII – phone number.",
        "date_of_birth": "PII – birth date.",
    },
}
for table, cols in column_comments.items():
    for col, comment in cols.items():
        spark.sql(f"ALTER TABLE {CATALOG}.{table} ALTER COLUMN {col} COMMENT '{comment}'")

# COMMAND ----------

# MAGIC %md ## 4. Unity Catalog tags (ingested by OpenMetadata as tags)

# COMMAND ----------

def try_sql(stmt: str):
    try:
        spark.sql(stmt)
    except Exception as e:  # tag support on views differs between runtimes – never fail the setup for it
        print(f"skipped: {stmt[:90]}… ({str(e).splitlines()[0][:100]})")

try_sql(f"ALTER TABLE {CATALOG}.product.swiss_address_master SET TAGS ('data_product' = 'swiss_address_master', 'domain' = 'location')")
try_sql(f"ALTER VIEW {CATALOG}.product.customer_address_link SET TAGS ('data_product' = 'swiss_address_master', 'domain' = 'location')")
try_sql(f"ALTER VIEW {CATALOG}.product_pii.customer_address_link_full SET TAGS ('data_product' = 'swiss_address_master', 'domain' = 'location', 'classification' = 'restricted')")
for col, kind in [("full_name", "name"), ("email", "email"), ("phone", "phone"), ("date_of_birth", "birthdate")]:
    try_sql(f"ALTER TABLE {CATALOG}.curated.customer_address_pii ALTER COLUMN {col} SET TAGS ('pii' = '{kind}')")

# COMMAND ----------

# MAGIC %md ## 5. Metadata access for OpenMetadata (optional)
# MAGIC The ingestion principal reads metadata and lineage. Consumer access is **not** granted here.

# COMMAND ----------

om_principal = dbutils.widgets.get("om_ingestion_principal").strip()
if om_principal:
    spark.sql(f"GRANT USE CATALOG, USE SCHEMA, SELECT ON CATALOG {CATALOG} TO `{om_principal}`")
    print(f"Granted metadata read access to {om_principal}")

# COMMAND ----------

# What an approved Masked consumer will see:
display(spark.sql(f"SELECT customer_id, full_name, email, phone, birth_year, locality FROM {CATALOG}.product.customer_address_link LIMIT 10"))
