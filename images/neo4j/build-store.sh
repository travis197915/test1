#!/usr/bin/env bash
# Import the CSV files into a store under /graph/data and build its indexes. Runs inside the image build.
set -euo pipefail

CONF=/var/lib/neo4j/conf/neo4j.conf
{
  echo "server.directories.data=/graph/data"
  echo "server.memory.heap.initial_size=384m"
  echo "server.memory.heap.max_size=384m"
  echo "server.memory.pagecache.size=128m"
  echo "dbms.security.auth_enabled=false"        # this stage only; the final image has its own configuration
  echo "dbms.usage_report.enabled=false"
  echo "server.default_listen_address=127.0.0.1"
} >> "$CONF"
mkdir -p /graph/data

I=/import
HEAP_SIZE=512m neo4j-admin database import full neo4j \
  --overwrite-destination=true --array-delimiter="|" --multiline-fields=true \
  --skip-bad-relationships=true --skip-duplicate-nodes=true --max-off-heap-memory=256m \
  --nodes="$I/concepts.csv" --nodes=Name="$I/names.csv" --nodes=Brand="$I/brands.csv" \
  --nodes=Abbreviation="$I/abbreviations.csv" --nodes=Trial="$I/trials.csv" \
  --relationships=CALLED="$I/called.csv" --relationships=BRAND_OF="$I/brand_of.csv" \
  --relationships=INDICATED_FOR="$I/indicated_for.csv" --relationships=BROADER="$I/broader.csv" \
  --relationships=HAS_ACTION="$I/has_action.csv" --relationships=BELONGS_TO="$I/belongs_to.csv" \
  --relationships=SEE_ALSO="$I/see_also.csv" --relationships=STUDIED_WITH="$I/studied_with.csv" \
  --relationships=STANDS_FOR="$I/stands_for.csv" --relationships=STUDIES="$I/studies.csv"

neo4j start
for i in $(seq 1 90); do
  if cypher-shell -a bolt://127.0.0.1:7687 "RETURN 1" >/dev/null 2>&1; then break; fi
  sleep 2
done
cypher-shell -a bolt://127.0.0.1:7687 -f /build/schema.cypher
cypher-shell -a bolt://127.0.0.1:7687 "CALL db.awaitIndexes(900)"
cypher-shell -a bolt://127.0.0.1:7687 "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY nodes DESC"
cypher-shell -a bolt://127.0.0.1:7687 "SHOW INDEXES YIELD name, state, populationPercent RETURN name, state, populationPercent"
neo4j stop

# Without a system database the final image creates a fresh one on first start and takes its password from NEO4J_AUTH.
rm -rf /graph/data/databases/system /graph/data/transactions/system /graph/data/dbms
chown -R neo4j:neo4j /graph/data
du -sh /graph/data
