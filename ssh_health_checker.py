import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, Optional

import paramiko
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException
from tenacity import retry, stop_after_attempt, wait_exponential

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

class SSHHealthChecker:
    def __init__(self, redis_url: str, private_key_path: str):
        self.redis_client = redis.from_url(redis_url)
        self.private_key_path = private_key_path
        self.private_key = None
        self.last_check_time = None
        self._load_private_key()
    
    def _load_private_key(self):
        """Load the RSA private key"""
        try:
            key = paramiko.RSAKey.from_private_key_file(self.private_key_path, password="polaris")
            self.private_key = key
        except Exception as e:
            logger.error(f"Failed to load private key: {str(e)}")
            raise

    async def get_compute_resources_from_redis(self) -> Dict:
        """Fetch compute resources from Redis"""
        try:
            resources = await self.redis_client.get('compute_resources')
            if resources:
                return json.loads(resources)
            return {}
        except Exception as e:
            logger.error(f"Failed to fetch compute resources from Redis: {str(e)}")
            return {}

    async def ping_redis(self) -> bool:
        """Check Redis connectivity"""
        try:
            await self.redis_client.ping()
            return True
        except Exception as e:
            logger.error(f"Redis ping failed: {str(e)}")
            return False

    @retry(stop=stop_after_attempt(2), wait=wait_exponential(multiplier=1, min=4, max=10))
    async def check_ssh_connection(self, ssh_url: str, username: str) -> Dict[str, any]:
        """Check SSH connection for a given compute resource"""
        result = {
            "accessible": False,
            "authentication_successful": False,
            "last_checked": datetime.utcnow().isoformat(),
            "ssh_accessible": False,
            "ssh_error": None,
            "ssh_response_time_ms": None,
            "tcp_accessible": False,
            "tcp_error": None,
            "tcp_response_time_ms": None
        }

        try:
            # Parse SSH URL
            if not ssh_url.startswith('ssh://'):
                raise ValueError("Invalid SSH URL format")
            
            # Remove ssh:// and split host and port
            host_port = ssh_url[6:].split('@')[1]
            host, port = host_port.split(':')
            port = int(port)

            # First check TCP connectivity
            tcp_start = datetime.utcnow()
            reader, writer = await asyncio.open_connection(host, port)
            tcp_end = datetime.utcnow()
            writer.close()
            await writer.wait_closed()
            
            result["tcp_accessible"] = True
            result["tcp_response_time_ms"] = int((tcp_end - tcp_start).total_seconds() * 1000)

            # Now check SSH connectivity
            ssh_start = datetime.utcnow()
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            ssh.connect(
                hostname=host,
                port=port,
                username=username,
                pkey=self.private_key,
                timeout=5
            )
            
            ssh_end = datetime.utcnow()
            ssh.close()

            result["ssh_accessible"] = True
            result["authentication_successful"] = True
            result["accessible"] = True
            result["ssh_response_time_ms"] = int((ssh_end - ssh_start).total_seconds() * 1000)

        except ConnectionRefusedError:
            result["tcp_error"] = "Connection refused"
        except TimeoutError:
            result["tcp_error"] = "Connection timed out"
        except paramiko.AuthenticationException:
            result["ssh_error"] = "Authentication failed"
            result["ssh_accessible"] = True  # SSH server is responding but auth failed
        except paramiko.SSHException as e:
            result["ssh_error"] = f"SSH error: {str(e)}"
        except Exception as e:
            result["ssh_error"] = str(e)

        return result

    async def update_resource_status(self, resource_id: str, status: Dict):
        """Update resource status in Redis"""
        try:
            resources = await self.get_compute_resources_from_redis()
            if resource_id in resources:
                resources[resource_id]['status'] = status
                await self.redis_client.set('compute_resources', json.dumps(resources))
                # Update last check time
                self.last_check_time = datetime.utcnow()
        except Exception as e:
            logger.error(f"Failed to update resource status in Redis: {str(e)}")

    async def check_all_resources(self):
        """Check all compute resources"""
        resources = await self.get_compute_resources_from_redis()
        
        for resource_id, resource in resources.items():
            try:
                network_config = resource.get('network', {})
                ssh_url = network_config.get('ssh')
                username = network_config.get('username', 'root')
                
                if not ssh_url:
                    continue
                
                status = await self.check_ssh_connection(ssh_url, username)
                await self.update_resource_status(resource_id, status)
                
            except Exception as e:
                logger.error(f"Error checking resource {resource_id}: {str(e)}")

    async def run_periodic_checks(self, interval_seconds: int = 600):
        """Run periodic checks every interval_seconds (default 10 minutes)"""
        while True:
            try:
                await self.check_all_resources()
                await asyncio.sleep(interval_seconds)
            except Exception as e:
                logger.error(f"Error in periodic check: {str(e)}")
                await asyncio.sleep(60)  # Wait a minute before retrying on error

    async def get_health_status(self) -> Dict:
        """Get service health status"""
        return {
            "status": "healthy" if await self.ping_redis() else "unhealthy",
            "last_check_time": self.last_check_time.isoformat() if self.last_check_time else None,
            "redis_connected": await self.ping_redis()
        }

# Global checker instance
checker: Optional[SSHHealthChecker] = None

@app.on_event("startup")
async def startup_event():
    """Initialize the SSH checker on startup"""
    global checker
    import os
    redis_url = os.getenv('REDIS_URL', 'redis://localhost:6379/0')
    private_key_path = os.getenv('SSH_PRIVATE_KEY_PATH', '/app/ssh_key')
    checker = SSHHealthChecker(redis_url=redis_url, private_key_path=private_key_path)
    # Start periodic checks in the background
    asyncio.create_task(checker.run_periodic_checks())

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    if not checker:
        raise HTTPException(status_code=503, detail="Service not initialized")
    return await checker.get_health_status()

@app.post("/check/now")
async def force_check():
    """Force an immediate check of all resources"""
    if not checker:
        raise HTTPException(status_code=503, detail="Service not initialized")
    await checker.check_all_resources()
    return {"status": "success", "message": "Check completed"} 