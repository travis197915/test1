# The lookup tables, with their data inside the image. Nothing is written at run time.
ARG REDIS_IMAGE=redis:8-alpine
FROM ${REDIS_IMAGE}
COPY --chown=redis:redis context.rdb /context/context.rdb
COPY --chown=redis:redis redis.conf /context/redis.conf
COPY --chmod=755 start.sh /usr/local/bin/start-lookup.sh
EXPOSE 6379
CMD ["/usr/local/bin/start-lookup.sh"]
LABEL org.opencontainers.image.title="Toystack context lookup" \
      org.opencontainers.image.description="Wording, written-form, abbreviation and trial-name tables for the context service, in Redis with the search engine."
