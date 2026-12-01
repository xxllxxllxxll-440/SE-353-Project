# Docker Deployment

## 1. Pulling the Repo

Navigate to where the server will be hosted and pull the GitHub.

```bash
git clone https://github.com/xxllxxllxxll-440/SE-353-Project
```

## Docker Compose File

```Docker Compose
services:
  web:
    image: ghcr.io/benoitc/gunicorn:latest
    ports:
      - "8000:8000"
    volumes:
      - ./repo-location:/app
    command: ["myapp:app", "--workers", "4"]
```
