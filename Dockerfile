FROM ghcr.io/oxsecurity/megalinter-terraform:v10.2.0@sha256:693439a47a7c400baa1a9d14dae2f9fb2f9a8954cab0de35048f6cd0f63fc22e

# Install git-crypt
RUN apk add --no-cache git-crypt
