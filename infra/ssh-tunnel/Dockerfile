FROM alpine:3.22
RUN apk add --no-cache openssh-client curl su-exec && adduser -D tunnel
COPY connect.sh /usr/local/bin/connect
ENTRYPOINT ["/bin/sh", "/usr/local/bin/connect"]
