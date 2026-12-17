# The checkout is the source of truth. Never fetch a moving aria2 branch at build time.
FROM debian:trixie-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    autoconf automake autopoint autotools-dev ca-certificates g++ gettext \
    libc-ares-dev libexpat1-dev libsqlite3-dev libssh2-1-dev libssl-dev \
    libtool make pkg-config zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY AUTHORS COPYING ChangeLog LICENSE.OpenSSL Makefile.am NEWS README README.rst configure.ac ./
COPY deps/ deps/
COPY doc/ doc/
COPY lib/ lib/
COPY m4/ m4/
COPY po/ po/
COPY src/ src/
COPY test/Makefile.am test/
ARG BUILD_JOBS=2
RUN autoreconf -fi \
    && ./configure --disable-nls --without-gnutls --with-openssl \
       --without-libxml2 --with-libexpat --with-sqlite3 --with-libcares \
       --with-libssh2 --with-libz CFLAGS="-O2 -g0" CXXFLAGS="-O2 -g0" \
    && make -j"$BUILD_JOBS" -C deps \
    && make -j"$BUILD_JOBS" -C src \
    && install -s -m 0755 src/aria2c /usr/local/bin/aria2c

FROM debian:trixie-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libc-ares2 libexpat1 libsqlite3-0 libssh2-1t64 \
    libssl3t64 libstdc++6 zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 /downloads
COPY --from=build /usr/local/bin/aria2c /usr/local/bin/
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/aria2-entrypoint
COPY COPYING LICENSE.OpenSSL /usr/share/doc/aria2/
COPY deps/wslay/COPYING /usr/share/doc/aria2/COPYING.wslay
WORKDIR /downloads
ENV HOME=/tmp/aria2-home
USER 10001:10001
RUN aria2c --version
ENTRYPOINT ["/usr/local/bin/aria2-entrypoint"]
CMD ["--help"]

# Same binary, entrypoint and UID as the final image. No Python in the final image.
FROM runtime AS smoke
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*
COPY test/transfer-smoke.py /opt/transfer-smoke.py
USER 10001:10001
ENTRYPOINT ["python3", "/opt/transfer-smoke.py", "--container"]
CMD []

FROM runtime AS final
