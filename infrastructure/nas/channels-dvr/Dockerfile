FROM docker.io/library/debian@sha256:311f7a192fd9a92b165a86b32fa3aae9005b11849bfb1db2d4fd784559ee464f

# Install dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        curl \
        gnupg \
        ca-certificates \
        tzdata \
        xvfb \
        tini && \
    rm -rf /var/lib/apt/lists/*

# Add Google Chrome APT repo and install Chrome Stable
RUN curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg && \
    echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google-chrome.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends google-chrome-stable=159.0.8154.112-1 && \
    rm -rf /var/lib/apt/lists/*

# Create necessary directories
RUN mkdir -p /channels-dvr/data /data

# Copy and execute version extraction script
ADD extract-version.sh /usr/local/bin
RUN chmod +x /usr/local/bin/extract-version.sh && \
    /usr/local/bin/extract-version.sh && \
    rm /usr/local/bin/extract-version.sh

# Copy run script
ADD run.sh .
RUN chmod +x run.sh

# Set volume
VOLUME ["/channels-dvr"]

# Set tini as the init system
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["./run.sh"]
