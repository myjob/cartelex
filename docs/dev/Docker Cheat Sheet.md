 `2026-08-26

see also
[docs/dev/Docker Compose auto rebuild-deploy-restart](<docs/dev/Docker Compose auto rebuild-deploy-restart>)
[docs/infra/Native Docker Setup](<docs/infra/Native Docker Setup>)
# rebuild
```bash
docker compose build --no-cache celex-facts-backend-oi_dspy
```

if  sha256 in the IMAGE column is Docker telling you the container is still running the **old** image.

```
docker compose up -d --force-recreate celex-facts-backend-oi_dspy
```

Plain `docker compose up -d` would also work — Compose notices the image changed and recreates the container — but `--force-recreate` removes any doubt.


## Docker Timezone
```bash
date; date -u
docker exec <container> date
```


## Image size & build

```
docker image ls
docker image ls --format '{{.Repository}}:{{.Tag}}\t{{.CreatedAt}}' | column -t
docker image ls --format 'table {{.Repository}}\t{{.Tag}}\t{{.CreatedAt}}\t{{.Size}}'
```

<<<<<<< HEAD
# Docker  Diat


# Docker Desktop Removal

## check
```
docker context ls                      # is desktop-linux the active context?
du -sh ~/.docker/desktop
docker --context desktop-linux ps -a   # only works if Desktop is still running
docker --context desktop-linux volume ls
```

## drop

```
systemctl --user stop docker-desktop
sudo apt remove docker-desktop         # removes the package
docker context use default             # if ~/.docker/config.json still points at desktop-linux
rm -rf ~/.docker/desktop
```
=======


# Janitor


```
uv cache prune -- delete unused entries
pip cache purge
```

```
docker builder prune --filter until=72h      # build cache older than 3 days
docker image prune                           # dangling (<none>) images only
docker image prune -a --filter until=168h    # unused images older than 1 week
docker system df                             # check result
```
>>>>>>> 6b48469334b8533678d8754d9f2736ecaaf92406
