# Test-only TLS certificate

`localhost.pem` and `localhost-key.pem` are a self-signed P-256 certificate and key for
`127.0.0.1` and `localhost`, valid until 2126. They exist only so the streaming tests
can run an HTTPS server on the loopback interface (`tests/support/stream_server.py`).
The key is public on purpose: never trust this certificate anywhere else.

Made with:

```sh
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 36500 \
  -subj "/CN=neutralino-python test localhost" \
  -addext "subjectAltName=IP:127.0.0.1,DNS:localhost" \
  -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,digitalSignature,keyCertSign" \
  -keyout localhost-key.pem -out localhost.pem
```
