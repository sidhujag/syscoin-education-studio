FROM postgres@sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325 AS base

FROM base AS build
WORKDIR /build
COPY SHA256SUMS .
COPY inputs/ inputs/
# Use the base image's server headers. Disable host-specific tuning and LLVM bitcode.
RUN set -eu; \
    test "$(apk --print-arch)" = x86_64; \
    test "$(pg_config --version)" = "PostgreSQL 17.12"; \
    sha256sum -c SHA256SUMS; \
    apk --no-network --repositories-file /dev/null add $(awk '/[.]apk$/ {print $2}' SHA256SUMS); \
    tar -xzf inputs/pgvector.tar.gz --strip-components=1; \
    make -j2 OPTFLAGS="" with_llvm=no; \
    make OPTFLAGS="" with_llvm=no DESTDIR=/out install; \
    mkdir -p /out/usr/local/share/doc/pgvector; \
    cp LICENSE /out/usr/local/share/doc/pgvector/; \
    find /out -exec touch -d @1772045217 {} +

FROM base
COPY --from=build /out/usr/local/lib/ /usr/local/lib/
COPY --from=build /out/usr/local/share/ /usr/local/share/
