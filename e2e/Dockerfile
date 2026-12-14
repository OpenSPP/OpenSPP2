FROM mcr.microsoft.com/playwright:v1.60.0-jammy

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci && chown -R pwuser:pwuser /app

COPY --chown=pwuser:pwuser . .

USER pwuser

CMD ["npx", "playwright", "test"]
