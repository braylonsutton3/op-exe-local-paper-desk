# Security

This application is designed for local, single-user research. Do not expose the dashboard or SQLite journals to the public internet. The candle receiver uses a local secret URL token, but that does not make the service a hardened public API.

Never commit data/, .env files, webhook URLs, tunnel credentials, databases, logs, or backups. Rotate a secret if it is accidentally published and update the provider-side configuration. Report source-release security issues privately through the repository owner's GitHub contact.
