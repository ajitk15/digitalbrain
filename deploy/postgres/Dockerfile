# PostgreSQL 16 on Alpine, as before, with the pgvector extension added for the
# search-embedding index (platform_core/vector_index.py).
#
# The base is deliberately the same postgres:16-alpine the data directory was
# made by: pgvector's own image is Debian, and moving a cluster from musl to
# glibc changes how text sorts, which would leave its text indexes needing a
# rebuild. Here only the extension's files are added; nothing else changes.
#
# Built without LLVM bitcode (JIT is not used for these queries) and without
# -march=native, so the image runs on any x86-64 or arm64 host it is pulled to.
FROM postgres:16-alpine

ARG PGVECTOR_VERSION=0.8.0

RUN set -eux; \
    apk add --no-cache --virtual .pgvector-build build-base; \
    wget -qO /tmp/pgvector.tar.gz \
        "https://github.com/pgvector/pgvector/archive/refs/tags/v${PGVECTOR_VERSION}.tar.gz"; \
    mkdir /tmp/pgvector; \
    tar -xzf /tmp/pgvector.tar.gz -C /tmp/pgvector --strip-components=1; \
    make -C /tmp/pgvector OPTFLAGS="" with_llvm=no; \
    make -C /tmp/pgvector OPTFLAGS="" with_llvm=no install; \
    rm -rf /tmp/pgvector /tmp/pgvector.tar.gz; \
    apk del .pgvector-build
