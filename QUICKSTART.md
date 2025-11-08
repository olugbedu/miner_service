# Quick Start Guide - Miner Service

## Prerequisites

- Docker and Docker Compose installed
- Environment variables configured

## Quick Start

1. **Navigate to the miner service directory:**
   ```bash
   cd services/miner_service
   ```

2. **Set environment variables** (create a `.env` file or export them):
   ```bash
   export MINER_SERVICE_PORT=8000
   export MINER_SERVICE_KEY=your-service-key-here
   export REDIS_HOST=redis
   export REDIS_PORT=6379
   export FIREBASE_PROJECT_ID=your-project-id
   export FIREBASE_CLIENT_EMAIL=your-client-email
   export FIREBASE_PRIVATE_KEY_ID=your-private-key-id
   export FIREBASE_CREDENTIALS_PATH=/app/config/firebase-credentials.json
   ```

3. **Start the service:**
   ```bash
   docker-compose up -d
   ```

4. **Check service status:**
   ```bash
   docker-compose ps
   docker-compose logs -f
   ```

5. **Test the health endpoint:**
   ```bash
   curl http://localhost:8000/health
   ```

## Available Endpoints

Once running, the service provides these endpoints:

- `POST /api/v1/validate/ssh` - Test SSH connection
- `POST /api/v1/detect/specs` - Detect CPU/GPU/RAM/Storage
- `POST /api/v1/validate/proof-of-work` - Run benchmarks
- `POST /api/v1/validate/rental-port` - Check port availability
- `GET /health` - Health check

## Example Request

Test SSH connection:

```bash
curl -X POST http://localhost:8000/api/v1/validate/ssh \
  -H "Content-Type: application/json" \
  -d '{
    "connections": [
      {
        "ip": "192.168.1.100",
        "port": 22,
        "username": "root",
        "timeout": 5
      }
    ],
    "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...",
    "max_concurrent": 10
  }'
```

## Stopping the Service

```bash
docker-compose down
```

## Troubleshooting

### Service won't start

1. Check logs: `docker-compose logs miner-service`
2. Verify environment variables are set
3. Check that Firebase credentials file exists

### Port already in use

Change the port in docker-compose.yml:
```yaml
ports:
  - "8001:8000"  # Use port 8001 instead
```

### Connection errors

- Ensure Redis is accessible if using it
- Check network connectivity
- Verify service keys are correct

