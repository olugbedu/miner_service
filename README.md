# Miner Service

Standalone Miner Service with Validation Endpoints

## Overview

The Miner Service is a standalone FastAPI service that provides validation endpoints for miners. It accepts SSH private keys from the frontend UI (no hardcoded keys) and provides the following endpoints:

- `POST /api/v1/validate/ssh` - Test SSH connection
- `POST /api/v1/detect/specs` - Detect CPU/GPU/RAM/Storage
- `POST /api/v1/validate/proof-of-work` - Run benchmarks
- `POST /api/v1/validate/rental-port` - Check port availability

## Features

- **No Hardcoded Keys**: All SSH private keys are provided by the miner from the frontend UI
- **Standalone Service**: Can run independently with Docker Compose
- **Validation Endpoints**: All validation endpoints accept private keys from requests
- **Health Checks**: Includes health check endpoint for monitoring

## Running with Docker Compose

### Prerequisites

1. Docker and Docker Compose installed
2. Environment variables configured (see `.env.example`)

### Quick Start

1. **Navigate to the miner service directory:**
   ```bash
   cd services/miner_service
   ```

2. **Create a `.env` file** (or use environment variables):
   ```bash
   MINER_SERVICE_PORT=8000
   MINER_SERVICE_KEY=your-service-key
   REDIS_HOST=redis
   REDIS_PORT=6379
   FIREBASE_PROJECT_ID=your-project-id
   FIREBASE_CLIENT_EMAIL=your-client-email
   FIREBASE_PRIVATE_KEY_ID=your-private-key-id
   FIREBASE_CREDENTIALS_PATH=/app/config/firebase-credentials.json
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

## API Endpoints

### POST /api/v1/validate/ssh

Test SSH connection to one or more machines.

**Request Body:**
```json
{
  "connections": [
    {
      "ip": "192.168.1.100",
      "port": 22,
      "username": "root",
      "timeout": 5
    }
  ],
  "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...",
  "private_key_password": "optional-password",
  "max_concurrent": 10
}
```

**Response:**
```json
{
  "success": true,
  "message": "SSH validation completed: 1/1 connections successful",
  "total_tests": 1,
  "successful_connections": 1,
  "failed_connections": 0,
  "results": [...],
  "processing_time_ms": 1234
}
```

### POST /api/v1/detect/specs

Detect CPU/GPU/RAM/Storage specifications on a remote machine.

**Request Body:**
```json
{
  "ip": "192.168.1.100",
  "port": 22,
  "username": "root",
  "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...",
  "private_key_password": "optional-password",
  "timeout": 30
}
```

### POST /api/v1/validate/proof-of-work

Run benchmarks to validate proof-of-work capabilities.

**Request Body:**
```json
{
  "ip": "192.168.1.100",
  "port": 22,
  "username": "root",
  "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...",
  "private_key_password": "optional-password",
  "timeout": 15
}
```

### POST /api/v1/validate/rental-port

Check if a port is available on a remote machine.

**Request Body:**
```json
{
  "ip": "192.168.1.100",
  "port": 8080,
  "timeout": 5
}
```

## Environment Variables

- `PORT` - Service port (default: 8000)
- `SERVICE_NAME` - Service name (default: miner_service)
- `SERVICE_KEY` - Service API key for authentication
- `INTERFACE_GATEWAY_URL` - Gateway URL for service communication
- `REDIS_HOST` - Redis hostname
- `REDIS_PORT` - Redis port
- `FIREBASE_PROJECT_ID` - Firebase project ID
- `FIREBASE_CLIENT_EMAIL` - Firebase client email
- `FIREBASE_PRIVATE_KEY_ID` - Firebase private key ID
- `FIREBASE_CREDENTIALS_PATH` - Path to Firebase credentials file
- `ENCRYPTION_KEY` - Encryption key (optional)
- `USE_ENCRYPTION` - Enable encryption (true/false)
- `ENVIRONMENT` - Environment (development/production)
- `LOG_LEVEL` - Logging level (INFO, DEBUG, etc.)

## Development

### Running Locally

```bash
# Install dependencies
pip install -r ../../requirements.txt

# Run the service
python service_entry.py
```

### Running with Hot Reload

```bash
uvicorn services.miner_service.service_entry:app --host 0.0.0.0 --port 8000 --reload
```

## Building the Docker Image

```bash
docker build -f Dockerfile -t polaris-miner-service:latest ../..
```

## Troubleshooting

### Service won't start

1. Check logs: `docker-compose logs miner-service`
2. Verify environment variables are set correctly
3. Check that Firebase credentials file exists at the specified path

### Connection errors

- Ensure Redis is running and accessible
- Check network connectivity between services
- Verify service keys are correct

### Private key errors

- Ensure private key is in PEM format
- Check if private key is encrypted and password is provided
- Verify private key has correct permissions

## Security Notes

- **Never commit private keys** to version control
- **Use environment variables** for sensitive configuration
- **Enable encryption** in production environments
- **Validate private keys** before processing requests
- **Use HTTPS** in production

