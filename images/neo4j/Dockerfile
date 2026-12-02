# The context graph, with its data inside the image. Read only at run time.
#
# Stage 1 runs on the build machine's own processor, imports the CSV files, builds the indexes and
# throws the system database away, so the first start in the final image sets its own password.
# Stage 2 only copies the finished store, so the image can be built for another processor
# (--platform linux/amd64) without running anything under emulation.
ARG NEO4J_IMAGE=neo4j:5.26.26-community

FROM --platform=$BUILDPLATFORM ${NEO4J_IMAGE} AS importer
COPY import/ /import/
COPY schema.cypher build-store.sh /build/
RUN bash /build/build-store.sh

FROM ${NEO4J_IMAGE}
COPY --from=importer --chown=neo4j:neo4j /graph/data /graph/data
ENV NEO4J_server_directories_data=/graph/data \
    NEO4J_server_databases_default__to__read__only=true \
    NEO4J_server_memory_heap_initial__size=512m \
    NEO4J_server_memory_heap_max__size=512m \
    NEO4J_server_memory_pagecache_size=512m \
    NEO4J_dbms_usage__report_enabled=false
LABEL org.opencontainers.image.title="Toystack context graph" \
      org.opencontainers.image.description="Drugs, diseases, brands, abbreviations and trial names as a Neo4j graph, built from the PubMed 2026 baseline, MeSH 2026, the FDA drug directory and the EMA medicines list."
