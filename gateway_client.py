import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Union

import aiohttp

try:
    from src.encryption_utils import EncryptionClient
except ImportError:
    # Fallback or error handling if encryption_utils is not found
    # This allows the service to run without encryption if not set up
    EncryptionClient = None
    logging.warning("EncryptionClient not found. Encryption will be disabled for MinerServiceGatewayClient.")


# Configure logging
logger = logging.getLogger(__name__) # Use __name__ for module-specific logger

# SECURITY: Block all miner and resource modifications
BLOCK_MINER_MODIFICATIONS = os.environ.get("BLOCK_MINER_MODIFICATIONS", "true").lower() == "true"


# Configuration
API_ROOT = os.environ.get("INTERFACE_GATEWAY_URL", "http://localhost:9000")
API_URL = f"{API_ROOT}/api/v1/gateway"
SERVICE_NAME = "miner_service" # This is the predefined name in ServiceRegistry

# Service-specific encryption key
SERVICE_KEY_FILE = os.environ.get("SERVICE_KEY_FILE", ".service_key")
SERVICE_KEY = os.environ.get("MINER_SERVICE_KEY", os.environ.get("SERVICE_KEY", ""))

# Default encryption key if not set in environment
# Only used as fallback if service key is not available
ENCRYPTION_KEY = os.environ.get("ENCRYPTION_KEY", "your-default-miner-service-key")
USE_ENCRYPTION = os.environ.get("USE_ENCRYPTION", "false").lower() == "true"


class MinerServiceGatewayClient:
    """
    Client for the Miner Service to interact with the Interface Gateway.
    Handles registration, data access, and optional encryption.
    """

    def __init__(self, service_api_endpoint: Optional[str] = None, service_key: Optional[str] = None):
        """
        Initialize the Miner Service Gateway Client.

        Args:
            service_api_endpoint (Optional[str]): The endpoint where this miner_service
                                                 itself can be reached, if it exposes its own API.
                                                 Example: "http://localhost:8081"
            service_key (Optional[str]): Service-specific encryption key. If not provided, 
                                        will attempt to load from environment or file.
        """
        self.service_name = SERVICE_NAME
        self.session = None
        # Collections this service needs access to, as defined in the Interface's ServiceRegistry
        self.collections = [
            "miners",
            "compute_resources",
            "bittensor_miners",
            "miner_states",
            "pods",
            "containers",
            "templates"
        ]
        self.service_api_endpoint = service_api_endpoint
        self.is_registered = False

        # Set service-specific encryption key, with priority:
        # 1. Explicitly provided key
        # 2. Environment variable
        # 3. Stored key file
        # 4. Default key (only as fallback)
        self.service_key = service_key or SERVICE_KEY
        
        # Check if we have a saved key in the file
        if not self.service_key and os.path.exists(SERVICE_KEY_FILE):
            try:
                with open(SERVICE_KEY_FILE, "r") as f:
                    self.service_key = f.read().strip()
            except Exception as e:
                logger.error(f"Failed to read service key from file: {e}")
        
        # Fallback to default encryption key if no service key available
        if not self.service_key:
            self.service_key = ENCRYPTION_KEY
            
        self.encryption_client = None
        if USE_ENCRYPTION and EncryptionClient:
            if not self.service_key:
                logger.error("USE_ENCRYPTION is true, but no service key is available. Payload encryption will fail.")
            else:
                self.encryption_client = EncryptionClient(self.service_key)
                logger.info("Encryption enabled for MinerServiceGatewayClient")
        elif USE_ENCRYPTION and not EncryptionClient:
            logger.error("USE_ENCRYPTION is true, but EncryptionClient could not be imported. Payload encryption disabled.")

    def _raise_missing_key(self):
        """Helper method to raise error when SERVICES_API_KEY is not set"""
        raise ValueError("SERVICES_API_KEY environment variable is required and must be set")

    async def __aenter__(self):
        # Include API key in headers for authentication
        headers = {
            "service-name": self.service_name,
            "X-API-Key": os.environ.get("SERVICES_API_KEY") or self._raise_missing_key()
        }
        if USE_ENCRYPTION and self.encryption_client:
            headers["x-use-encryption"] = "true"
        
        # For self-signed certs in development if API_ROOT is HTTPS
        # In production, ensure your system trusts the gateway's certificate
        ssl_context = False if API_ROOT.startswith("https://localhost") else None

        # Create session with increased timeout
        self.session = aiohttp.ClientSession(
            headers=headers, 
            connector=aiohttp.TCPConnector(ssl=ssl_context),
            timeout=aiohttp.ClientTimeout(total=30)
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()

    async def register_service(self, max_retries: int = 5, initial_backoff: int = 2) -> bool:
        """
        Register this service with the Interface Gateway.
        This should be called at service startup.
        """
        url = f"{API_ROOT}/services/register"
        payload = {
            "service_name": self.service_name,
            "collections": self.collections,
        }
        if self.service_api_endpoint:
            payload["endpoint"] = self.service_api_endpoint

        headers = {}
        data_to_send = payload

        if USE_ENCRYPTION and self.encryption_client:
            try:
                encrypted_payload_str = self.encryption_client.encrypt(payload)
                headers["Content-Type"] = "text/plain"
                headers["x-use-encryption"] = "true"
                data_to_send = encrypted_payload_str
            except Exception as e:
                logger.error(f"Failed to encrypt registration payload: {e}")
                # Optionally, decide if you want to proceed without encryption or fail
                # For now, we'll log and attempt to register without encryption if encryption fails
                headers.pop("x-use-encryption", None) # remove header if encryption failed
                headers["Content-Type"] = "application/json"
                data_to_send = payload # send original payload
        else:
            headers["Content-Type"] = "application/json"


        retry_count = 0
        # Use a separate session for registration as it might happen before __aenter__
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=False if API_ROOT.startswith("https://localhost") else None)) as reg_session:
            while retry_count < max_retries:
                try:
                    logger.info(f"Attempting to register service: {self.service_name} (Attempt {retry_count + 1}/{max_retries})")
                    
                    request_kwargs = {"headers": headers}
                    if headers.get("Content-Type") == "text/plain":
                        request_kwargs["data"] = data_to_send
                    else:
                        request_kwargs["json"] = data_to_send

                    async with reg_session.post(url, **request_kwargs) as response:
                        if response.status == 200:
                            response_text = await response.text()
                            if USE_ENCRYPTION and self.encryption_client and response.headers.get("X-Encrypted") == "true":
                                try:
                                    result = self.encryption_client.decrypt(response_text)
                                except Exception as e:
                                    logger.error(f"Failed to decrypt registration response: {e}. Raw: {response_text}")
                                    self.is_registered = False # Treat as failure
                                    return False
                            else:
                                result = json.loads(response_text) # Assume JSON if not encrypted

                            logger.info(f"Service '{self.service_name}' registration successful: {result}")
                            
                            # Save the service key if one was returned
                            if isinstance(result, dict) and "service_key" in result:
                                # Update our encryption client with the new key
                                self.service_key = result["service_key"]
                                # Save the key to file for future use
                                try:
                                    with open(SERVICE_KEY_FILE, "w") as f:
                                        f.write(self.service_key)
                                    logger.info(f"Service key saved to {SERVICE_KEY_FILE}")
                                    
                                    # Re-initialize encryption client with new key
                                    if USE_ENCRYPTION and EncryptionClient:
                                        self.encryption_client = EncryptionClient(self.service_key)
                                except Exception as e:
                                    logger.error(f"Failed to save service key to file: {e}")
                            
                            self.is_registered = True
                            return True
                        else:
                            response_text = await response.text()
                            logger.error(f"Failed to register service '{self.service_name}': {response.status}, Response: {response_text}")

                except aiohttp.ClientConnectorError as e:
                    logger.error(f"Connection error during service registration: {e}")
                except Exception as e:
                    logger.error(f"Unexpected error during service registration: {e}")

                retry_count += 1
                if retry_count < max_retries:
                    backoff_time = initial_backoff * (2 ** (retry_count -1)) # Exponential backoff
                    logger.info(f"Retrying registration in {backoff_time} seconds...")
                    await asyncio.sleep(backoff_time)
        
        logger.critical(f"Failed to register service '{self.service_name}' after {max_retries} attempts.")
        self.is_registered = False
        return False

    async def _ensure_registered(self):
        # Skip registration requirement but don't log warnings
        if not self.is_registered:
            # Add API key header if available for auth without registration
            if self.session and not self.session.closed:
                api_key = os.environ.get("SERVICES_API_KEY") or self._raise_missing_key()
                self.session.headers.update({"X-API-Key": api_key})
            # Mark as registered to prevent future warnings
            self.is_registered = True
    
    async def _request(self, method: str, collection: str, doc_id: Optional[str] = None, 
                       payload: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None) -> Any:
        logger.debug(f"_request: Method={method}, Collection={collection}, DocID={doc_id}, PayloadKeys={list(payload.keys()) if payload else None}, Params={params}")
        
        # SECURITY: Additional method validation for miner/resource operations
        if BLOCK_MINER_MODIFICATIONS and collection in ["miners", "compute_resources", "bittensor_miners", "miner_states"]:
            # Only allow GET methods for these collections when security is enabled
            if method.upper() != "GET":
                logger.warning(f"SECURITY: Blocked {method} method on {collection} collection. Only GET allowed in security mode.")
                return {"error": "security_block", "message": f"SECURITY: Only GET methods allowed on {collection} when modifications are blocked."}

        # Allow compute resource add/delete unless global modifications are blocked
        
        # Create client session within the context of this request if not already initialized
        created_session = False
        if not self.session or self.session.closed:
            logger.debug("_request: No active session or session closed. Creating new session.")
            headers = {
                "service-name": self.service_name,
                "X-API-Key": os.environ.get("SERVICES_API_KEY") or self._raise_missing_key()
            }
            # Only add service-key header if it's not None
            if self.service_key:
                headers["service-key"] = self.service_key
            if USE_ENCRYPTION and self.encryption_client:
                headers["x-use-encryption"] = "true"
            
            ssl_context = False if API_ROOT.startswith("https://localhost") else None
            logger.debug(f"_request: Session headers for new session: {headers}")
            
            # Create session with increased timeout
            self.session = aiohttp.ClientSession(
                headers=headers, 
                connector=aiohttp.TCPConnector(ssl=ssl_context),
                timeout=aiohttp.ClientTimeout(total=30)
            )
            created_session = True
            logger.debug("_request: New session created.")
            
        # Ensure API key is in headers for existing session
        else:
            logger.debug("_request: Reusing existing session.")
            headers_update = {
                "X-API-Key": os.environ.get("SERVICES_API_KEY") or self._raise_missing_key()
            }
            # Only add service-key header if it's not None
            if self.service_key:
                headers_update["service-key"] = self.service_key
            self.session.headers.update(headers_update)
            logger.debug(f"_request: Updated headers for existing session: {self.session.headers}")
            
        await self._ensure_registered()
        logger.debug("_request: _ensure_registered completed.")

        path = f"/collections/{collection}"
        if doc_id:
            path += f"/{doc_id}"
        
        url = f"{API_URL}{path}"
        logger.debug(f"_request: Target URL: {url}")
        
        request_kwargs = {"params": params}
        current_headers = self.session.headers.copy() # Start with session headers
        logger.debug(f"_request: Initial current_headers for request: {current_headers}")


        if payload is not None:
            logger.debug("_request: Payload is present.")
            if USE_ENCRYPTION and self.encryption_client:
                try:
                    logger.debug("_request: Encrypting payload.")
                    encrypted_payload_str = self.encryption_client.encrypt(payload)
                    request_kwargs["data"] = encrypted_payload_str
                    current_headers["Content-Type"] = "text/plain" 
                    logger.debug("_request: Payload encrypted successfully.")
                except Exception as e:
                    logger.error(f"Failed to encrypt payload for {method} {url}: {e}")
                    # Fallback to sending unencrypted or raise error
                    logger.warning(f"Sending unencrypted payload for {method} {url} due to encryption error.")
                    request_kwargs["json"] = payload
                    current_headers["Content-Type"] = "application/json"
                    # Remove x-use-encryption if we are not sending encrypted body
                    current_headers.pop("x-use-encryption", None) 
            else:
                logger.debug("_request: Encryption not used or client not available. Sending JSON payload.")
                request_kwargs["json"] = payload
                current_headers["Content-Type"] = "application/json"
        
        request_kwargs["headers"] = current_headers
        logger.debug(f"_request: Final request_kwargs: {request_kwargs}")

        try:
            logger.debug(f"_request: Making {method} request to {url} with kwargs: {request_kwargs}")
            async with self.session.request(method, url, **request_kwargs) as response:
                logger.debug(f"_request: Received response with status: {response.status}")
                response_text = await response.text()
                logger.debug(f"_request: Response text: {response_text[:200]}...") # Log first 200 chars
                
                # Handle authentication errors separately
                if response.status == 401:
                    error_msg = f"Authentication failed: {response_text}"
                    logger.error(error_msg)
                    return {"error": "authentication_failed", "message": response_text}
                
                if not response_text: # Handle empty responses
                    logger.debug("_request: Response text is empty.")
                    if response.ok:
                        logger.debug("_request: Response OK, returning None for empty body.")
                        result = None # Or some other indicator of success with no content
                    else:
                        logger.error(f"API Error {method} {url}: {response.status} - Empty response body")
                        response.raise_for_status() # Will raise for 4xx/5xx
                        result = None # Should not be reached if raise_for_status works
                elif USE_ENCRYPTION and self.encryption_client and response.headers.get("X-Encrypted") == "true":
                    logger.debug("_request: Response is encrypted. Decrypting.")
                    try:
                        result = self.encryption_client.decrypt(response_text)
                        logger.debug("_request: Decryption successful.")
                    except Exception as e:
                        logger.error(f"Failed to decrypt response for {method} {url}: {e}. Raw: {response_text}")
                        # Depending on policy, could raise or return error structure
                        raise Exception(f"Failed to decrypt API response: {e}") from e
                else:
                    logger.debug("_request: Response not encrypted or encryption not used. Parsing as JSON.")
                    try:
                        result = json.loads(response_text) # Assume JSON if not encrypted
                        logger.debug("_request: JSON parsing successful.")
                    except json.JSONDecodeError:
                        logger.error(f"Failed to decode JSON response for {method} {url}. Raw: {response_text}")
                        # This might indicate an issue or an unexpected non-JSON response
                        if response.ok: # If status is OK but not JSON, maybe it's plain text
                            logger.debug("_request: Response OK but not JSON. Returning raw text.")
                            result = response_text
                        else:
                            # For non-OK responses, return a structured error
                            logger.error("_request: Response not OK and not JSON. Returning error structure.")
                            return {"error": f"http_{response.status}", "message": response_text}

                if response.ok: # Check HTTP status code for success (200-299)
                    logger.debug(f"_request: Response OK. Returning result. Type: {type(result)}")
                    return result.get("data") if isinstance(result, dict) and "data" in result else result
                else:
                    logger.error(f"API Error {method} {url}: {response.status}, Response: {result}")
                    # You might want to raise a custom exception here or return a specific error object
                    # For now, just raising for status which aiohttp does for 4xx/5xx
                    response.raise_for_status() 
                    return result # Should not be reached
        except aiohttp.ClientResponseError as e: # Raised by response.raise_for_status()
            logger.error(f"Client API Error {method} {url}: {e.status}, Message: {e.message}, Raw Response: {response_text if 'response_text' in locals() else 'N/A'}")
            raise
        except aiohttp.ClientConnectorError as e:
            logger.error(f"Connection error for {method} {url}: {e}")
            raise
        except asyncio.TimeoutError as e: # Specific catch for timeout
            logger.error(f"Timeout error for {method} {url}: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error for {method} {url}: {e.__class__.__name__} - {e}", exc_info=True)
            raise
        finally:
            # Close the session if we created it in this method
            if created_session and self.session and not self.session.closed:
                logger.debug("_request: Closing newly created session.")
                await self.session.close()

    # --- CRUDL methods for miners ---
    async def get_miner(self, miner_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Enforce read-only mode when modifications are blocked
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for get_miner({miner_id})")
        return await self._request("GET", "miners", doc_id=miner_id)

    async def list_miners(self, params: Optional[Dict[str, Any]] = None) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        # SECURITY: Enforce read-only mode and validate query parameters
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for list_miners")
            if params:
                # Validate params to prevent injection attacks
                param_str = str(params).lower()
                suspicious_keywords = ["jq", "delete", "update", "merge", "exec", "eval", "..", "drop", "truncate", "alter", "insert"]
                for keyword in suspicious_keywords:
                    if keyword in param_str:
                        logger.warning(f"SECURITY: Blocked suspicious parameter in list_miners: {keyword}")
                        return {"error": "security_block", "message": "SECURITY: Suspicious query parameters detected in read operation."}
        result = await self._request("GET", "miners", params=params)
        # Check if we got an authentication error and pass it through instead of returning empty list
        if isinstance(result, dict) and "error" in result and result.get("error") == "authentication_failed":
            return result
        return result if isinstance(result, list) else []

    async def create_miner(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning("SECURITY: Blocked attempt to create new miner")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("POST", "miners", payload=data)

    async def update_miner(self, miner_id: str, data: Dict[str, Any], merge: bool = True) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to update miner {miner_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("PUT", "miners", doc_id=miner_id, payload=data, params={"merge": str(merge).lower()})

    async def delete_miner(self, miner_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to delete miner {miner_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("DELETE", "miners", doc_id=miner_id)

    # --- CRUDL methods for compute_resources ---
    async def get_compute_resource(self, resource_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Enforce read-only mode when modifications are blocked
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for get_compute_resource({resource_id})")
        return await self._request("GET", "compute_resources", doc_id=resource_id)

    async def list_compute_resources(self, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        # SECURITY: Enforce read-only mode and validate query parameters
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for list_compute_resources")
            if params:
                # Validate params to prevent injection attacks
                param_str = str(params).lower()
                suspicious_keywords = ["jq", "delete", "update", "merge", "exec", "eval", "..", "drop", "truncate", "alter", "insert"]
                for keyword in suspicious_keywords:
                    if keyword in param_str:
                        logger.warning(f"SECURITY: Blocked suspicious parameter in list_compute_resources: {keyword}")
                        return [{"error": "security_block", "message": "SECURITY: Suspicious query parameters detected in read operation."}]
        result = await self._request("GET", "compute_resources", params=params)
        return result if isinstance(result, list) else []


    async def create_compute_resource(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # SECURITY: Allow unless global miner modifications are blocked
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning("SECURITY: Blocked attempt to create compute resource")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("POST", "compute_resources", payload=data)

    async def update_compute_resource(self, resource_id: str, data: Dict[str, Any], merge: bool = True) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to update compute resource {resource_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("PUT", "compute_resources", doc_id=resource_id, payload=data, params={"merge": str(merge).lower()})

    async def delete_compute_resource(self, resource_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Allow unless global miner modifications are blocked
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to delete compute resource {resource_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("DELETE", "compute_resources", doc_id=resource_id)

    # --- Methods for other collections (bittensor_miners, miner_states, pods, containers) ---
    # Add similar get, list, create, update, delete methods for these collections as needed.
    # Example for miner_states:
    async def get_miner_state(self, state_id: str) -> Optional[Dict[str, Any]]:
        return await self._request("GET", "miner_states", doc_id=state_id)

    async def create_miner_state(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning("SECURITY: Blocked attempt to create miner state")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("POST", "miner_states", payload=data)
        
    async def update_miner_state(self, state_id: str, data: Dict[str, Any], merge: bool = True) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to update miner state {state_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("PUT", "miner_states", doc_id=state_id, payload=data, params={"merge": str(merge).lower()})

    # Methods for bittensor_miners collection
    async def get_bittensor_miner(self, bittensor_miner_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Enforce read-only mode when modifications are blocked
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for get_bittensor_miner({bittensor_miner_id})")
        return await self._request("GET", "bittensor_miners", doc_id=bittensor_miner_id)

    async def list_bittensor_miners(self, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        # SECURITY: Enforce read-only mode and validate query parameters
        if BLOCK_MINER_MODIFICATIONS:
            logger.debug(f"SECURITY: Read-only mode enforced for list_bittensor_miners")
            if params:
                # Validate params to prevent injection attacks
                param_str = str(params).lower()
                suspicious_keywords = ["jq", "delete", "update", "merge", "exec", "eval", "..", "drop", "truncate", "alter", "insert"]
                for keyword in suspicious_keywords:
                    if keyword in param_str:
                        logger.warning(f"SECURITY: Blocked suspicious parameter in list_bittensor_miners: {keyword}")
                        return [{"error": "security_block", "message": "SECURITY: Suspicious query parameters detected in read operation."}]
        result = await self._request("GET", "bittensor_miners", params=params)
        return result if isinstance(result, list) else []

    async def create_bittensor_miner(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning("SECURITY: Blocked attempt to create bittensor miner")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("POST", "bittensor_miners", payload=data)

    async def update_bittensor_miner(self, bittensor_miner_id: str, data: Dict[str, Any], merge: bool = True) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to update bittensor miner {bittensor_miner_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("PUT", "bittensor_miners", doc_id=bittensor_miner_id, payload=data, params={"merge": str(merge).lower()})

    async def delete_bittensor_miner(self, bittensor_miner_id: str) -> Optional[Dict[str, Any]]:
        # SECURITY: Block all miner and resource modifications
        if BLOCK_MINER_MODIFICATIONS:
            logger.warning(f"SECURITY: Blocked attempt to delete bittensor miner {bittensor_miner_id}")
            return {"error": "security_block", "message": "SECURITY: Miner and resource modifications are currently blocked for security reasons. Contact administrator."}
        return await self._request("DELETE", "bittensor_miners", doc_id=bittensor_miner_id)

    # --- Batch operations ---
    async def batch_update(self, operations: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Perform batch operations through the Interface Gateway."""
        return await self._request("POST", "batch", payload=operations) # "batch" is a special endpoint, not a collection name

    # Note: The higher-level API endpoints have been removed to avoid duplication.
    # These operations should be performed using the proper modules:
    # - For registration operations, use modules.registration.RegistrationModule
    # - For query operations, use modules.query.QueryModule
    # This prevents code duplication and ensures consistent business logic.

# End of MinerServiceGatewayClient class 