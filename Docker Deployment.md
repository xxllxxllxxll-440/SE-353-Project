# Docker Deployment

## 1. Pulling the Repo

Navigate to where the server will be hosted and pull the GitHub.

```bash
git clone --branch docker-setup https://github.com/xxllxxllxxll-440/SE-353-Project
```

## 2. Modify the example `compose.yaml`

The `compose.yaml` file provided in the repo is an example. You will need to modify it to meet the needs of your sever. The most important changes are listed below.

- `ports`
- `FLASK_SECRET_KEY`

You will need to generate a secret key for flask. You can do so by running this command:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

- `REGISTRATION_CODE`
- `DB_USER`
- `DB_PASSWORD`
- `MYSQL_ROOT_PASSWORD`

## 3. Check your Docker Compose config

```bash
docker compose config
```

You should have no warning or errors.

## 4. Build the Docker image for Flask

```bash
docker compose build
```

## 5. Start the Flask and MYSQL Servers

```bash
docker compose up -d
```

## 6. Initialize the SQL Database

You will need to use the variables from the docker compose file you modified.

```bash
docker compose exec -T db sh -c \
  'mysql -u root -p"$MYSQL_ROOT_PASSWORD" restaurant_project' \
  < database/app/01_create_database.sql
```

## 7. (Optional) Import the Sample Data

```bash
docker compose exec -T db sh -c \
  'mysql -u root -p"$MYSQL_ROOT_PASSWORD" restaurant_project' \
  < database/app/02_sample_data.sql
```
