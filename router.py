import json
import logging
import os
from typing import Dict, List, Optional, Union

import aiohttp
from fastapi import (APIRouter, Depends, Header, HTTPException, Request,
                     Response)
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from services.miner_service.gateway_client import (API_ROOT,
                                                   MinerServiceGatewayClient)
from services.miner_service.models import (BittensorRegistrationRequest,
                                           ComputeResource,
                                           MinerRegistrationRequest,
                                           MinerUpdateRequest,
                                           MinerUpdateResponse,
                                           UnifiedRegistrationRequest)
from services.miner_service.modules.query import QueryModule
from services.miner_service.modules.registration import RegistrationModule

# Configure logging
logger = logging.getLogger("miner-service-router")

# Initialize API router
miner_router = APIRouter(prefix="/miner", tags=["Miner Service"])

# Encryption settings
USE_ENCRYPTION = os.environ.get("USE_ENCRYPTION", "false").lower() == "true"

# Response models
class MinerResponse(BaseModel):
    success: bool
    message: str
    data: Optional[Dict] = None

# Dependency for gateway client
async def get_miner_gateway_client():
    """Get a MinerServiceGatewayClient instance for dependency injection"""
    client = MinerServiceGatewayClient()
    try:
        # Register the client if needed
        if not client.is_registered:
            await client.register_service()
        
        # Create session manually instead of using context manager
        headers = {"service-name": client.service_name}
        if USE_ENCRYPTION and client.encryption_client:
            headers["x-use-encryption"] = "true"
        
        # For self-signed certs in development if API_ROOT is HTTPS
        ssl_context = False if API_ROOT.startswith("https://localhost") else None
        
        client.session = aiohttp.ClientSession(
            headers=headers, 
            connector=aiohttp.TCPConnector(ssl=ssl_context)
        )
        
        yield client
        
        # Cleanup
        if client.session and not client.session.closed:
            await client.session.close()
            
    except Exception as e:
        logger.error(f"Error initializing miner gateway client: {type(e).__name__} - {str(e)} - Repr: {repr(e)}", exc_info=True)
        # Make sure to close the session even in case of error
        if hasattr(client, 'session') and client.session and not client.session.closed:
            await client.session.close()
        raise HTTPException(status_code=500, detail=f"Miner service unavailable: {type(e).__name__} - {str(e)}")

# Registration module dependency
async def get_registration_module(client: MinerServiceGatewayClient = Depends(get_miner_gateway_client)):
    """Get a RegistrationModule instance for dependency injection"""
    registration_module = RegistrationModule(gateway_client=client)
    try:
        yield registration_module
    finally:
        try:
            # We assume RegistrationModule has a cleanup method similar to QueryModule
            if hasattr(registration_module, 'cleanup'):
                await registration_module.cleanup()
        except Exception as e:
            logger.error(f"Error during registration_module cleanup: {e}")

# Query module dependency
async def get_query_module(client: MinerServiceGatewayClient = Depends(get_miner_gateway_client)):
    """Get a QueryModule instance for dependency injection"""
    query_module = QueryModule(gateway_client=client)
    try:
        yield query_module
    finally:
        try:
            await query_module.cleanup()
        except Exception as e:
            logger.error(f"Error during query_module cleanup: {e}")

# Utility for checking encryption
def require_encryption(request: Request):
    """Check if encryption is required and being used"""
    if USE_ENCRYPTION and not request.headers.get("x-use-encryption") == "true":
        raise HTTPException(
            status_code=403, 
            detail="Encryption required for this endpoint. Add 'x-use-encryption: true' header."
        )
    return True

# GET endpoints for miners
@miner_router.get("/miners", response_model=MinerResponse)
async def list_miners(
    request: Request,
    exclude_coldkey: Optional[str] = None,
    query_module: QueryModule = Depends(get_query_module)
):
    """
    List all registered miners
    
    Args:
        exclude_coldkey: Optional coldkey to exclude from results (filters out miners with this Bittensor coldkey)
    """
    try:
        miners = await query_module.list_miners(exclude_coldkey=exclude_coldkey)
        
        # Check if there was an authentication error
        if not miners["success"] and ("Authentication error" in miners.get("message", "") or "Authentication failed" in miners.get("message", "")):
            # Return a 401 Unauthorized response
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": miners.get("message", "Authentication failed: Service key is invalid or missing"),
                    "data": None
                }
            )
        
        # Prepare response data
        response_data = {"miners": miners.get("miners", []), "count": miners.get("count", 0)}
        
        # Add exclusion information if coldkey filtering was applied
        if exclude_coldkey and miners.get("excluded_miners_count", 0) > 0:
            response_data["excluded_miners_count"] = miners.get("excluded_miners_count", 0)
            response_data["excluded_coldkey"] = miners.get("excluded_coldkey")
        
        return MinerResponse(
            success=miners["success"],
            message=miners["message"] if "message" in miners else "Miners retrieved successfully",
            data=response_data if miners["success"] else None
        )
    except Exception as e:
        logger.error(f"Error listing miners: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to list miners: {str(e)}")

@miner_router.get("/miners/search", response_model=MinerResponse)
async def search_miners(
    request: Request,
    location: Optional[str] = None,
    resource_type: Optional[str] = None,
    has_bittensor: Optional[bool] = None,
    has_compute_resources: Optional[bool] = True,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    is_active: Optional[bool] = None,
    exclude_coldkey: Optional[str] = None,
    query_module: QueryModule = Depends(get_query_module)
):
    """
    Search for miners matching specific criteria.
    By default, filters out miners without compute resources (set has_compute_resources=false to include them).
    
    Args:
        exclude_coldkey: Optional coldkey to exclude from results (filters out miners with this Bittensor coldkey)
    """
    try:
        results = await query_module.search_miners_by_criteria(
            location=location,
            resource_type=resource_type,
            has_bittensor=has_bittensor,
            has_compute_resources=has_compute_resources,
            min_price=min_price,
            max_price=max_price,
            is_active=is_active,
            exclude_coldkey=exclude_coldkey
        )
        
        # Check if there was an authentication error
        if not results["success"] and ("Authentication error" in results.get("message", "") or "Authentication failed" in results.get("message", "")):
            # Return a 401 Unauthorized response
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": results.get("message", "Authentication failed: Service key is invalid or missing"),
                    "data": None
                }
            )
            
        # Prepare response data
        response_data = {"miners": results.get("miners", []), "count": results.get("count", 0)}
        
        # Add exclusion information if coldkey filtering was applied
        if exclude_coldkey and results.get("excluded_miners_count", 0) > 0:
            response_data["excluded_miners_count"] = results.get("excluded_miners_count", 0)
            response_data["excluded_coldkey"] = results.get("excluded_coldkey")
        
        return MinerResponse(
            success=results["success"],
            message=results.get("message", "Search completed"),
            data=response_data if results["success"] else None
        )
    except Exception as e:
        logger.error(f"Error searching miners: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to search miners: {str(e)}")

@miner_router.get("/miners/{miner_id}", response_model=MinerResponse)
async def get_miner(
    miner_id: str,
    request: Request,
    query_module: QueryModule = Depends(get_query_module)
):
    """
    Get a specific miner by ID
    """
    try:
        miner = await query_module.get_miner(miner_id)
        if not miner:
            return MinerResponse(
                success=False,
                message=f"Miner with ID {miner_id} not found"
            )
        return MinerResponse(
            success=True,
            message="Miner retrieved successfully",
            data={"miner": miner}
        )
    except Exception as e:
        logger.error(f"Error getting miner {miner_id}: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to get miner: {str(e)}")

@miner_router.get("/miners/{miner_id}/details", response_model=MinerResponse)
async def get_miner_by_id(
    miner_id: str,
    request: Request,
    query_module: QueryModule = Depends(get_query_module)
):
    """
    Get detailed information about a specific miner
    """
    try:
        result = await query_module.get_miner_details(miner_id)
        
        if not result.get("success", False):
            return MinerResponse(
                success=False,
                message=result.get("message", f"Miner with ID {miner_id} not found")
            )
        
        return MinerResponse(
            success=True,
            message="Miner details retrieved successfully",
            data=result
        )
    except Exception as e:
        logger.error(f"Error getting miner details: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to get miner details: {str(e)}")

@miner_router.get("/secure/miners/{miner_id}")
async def get_secure_miner_by_id(
    miner_id: str,
    request: Request,
    service_key: Optional[str] = Header(None, alias="service-key"),
    x_use_encryption: Optional[str] = Header(None),
    query_module: QueryModule = Depends(get_query_module)
):
    """
    Get encrypted details about a specific miner.
    
    This endpoint requires service-key authentication 
    and supports encrypted responses.
    """
    try:
        # Check for service key authentication
        from src.services.service_registry import service_registry
        service_name = request.headers.get("service-name")
        
        if not service_name or not service_key:
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": "Authentication failed: Service name and key required"
                }
            )
        
        # Verify the service key
        if not service_registry.verify_service_key(service_name, service_key):
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": "Authentication failed: Invalid service key"
                }
            )
        
        # Check if encryption is requested
        use_encryption = x_use_encryption == "true" and USE_ENCRYPTION
        encryption_key = None
        
        if use_encryption:
            # Get encryption key for the service
            encryption_key = service_registry.get_service_key(service_name)
            if not encryption_key:
                encryption_key = os.environ.get("ENCRYPTION_KEY", "")
        
        # Get miner details with optional encryption
        result = await query_module.get_encrypted_miner_details(
            miner_id, 
            encryption_key=encryption_key if use_encryption else None,
            service_name=service_name
        )
        
        # Handle encrypted responses differently
        if use_encryption and "_encrypted" in result and result["_encrypted"]:
            return Response(
                content=result["payload"],
                media_type="text/plain",
                headers={"X-Encrypted": "true"}
            )
        
        # Regular JSON response for non-encrypted results
        return MinerResponse(
            success=result.get("success", False),
            message=result.get("message", "Miner details retrieved"),
            data=result if result.get("success", False) else None
        )
    except Exception as e:
        logger.error(f"Error getting secure miner details: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to get secure miner details: {str(e)}")

# Unified registration endpoint
@miner_router.post("/unified-registration", response_model=MinerResponse)
async def unified_registration(
    request: Request,
    registration_module: RegistrationModule = Depends(get_registration_module)
):
    """
    Register a miner and with Bittensor in a single operation
    """
    try:
        # Check encryption if required
        if USE_ENCRYPTION and not request.headers.get("x-use-encryption") == "true":
            return MinerResponse(
                success=False,
                message="Encryption required for this endpoint"
            )
        
        # Get request body
        body = await request.json()
        
        # Create registration request from body and use the module
        reg_request = UnifiedRegistrationRequest(**body)
        result = await registration_module.unified_registration(reg_request)
        
        return MinerResponse(
            success=result.success,
            message=result.message,
            data={
                "miner_id": result.miner_id,
                "compute_resource_ids": result.compute_resource_ids,
                "miner_registered": result.miner_registered,
                "bittensor_registered": result.bittensor_registered,
                "bittensor_details": result.bittensor_details.dict() if result.bittensor_details else None
            }
        )
    except Exception as e:
        logger.error(f"Error in unified registration: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed unified registration: {str(e)}")

# Add regular registration endpoint
@miner_router.post("/register", response_model=MinerResponse)
async def register_miner(
    request: Request,
    registration_module: RegistrationModule = Depends(get_registration_module)
):
    """
    Register a new miner with compute resources
    """
    try:
        # Check encryption if required
        if USE_ENCRYPTION and not request.headers.get("x-use-encryption") == "true":
            return MinerResponse(
                success=False,
                message="Encryption required for this endpoint"
            )
        
        # Get request body
        body = await request.json()
        
        # Create registration request from body and use the module
        reg_request = MinerRegistrationRequest(**body)
        result = await registration_module.register_miner(reg_request)
        
        return MinerResponse(
            success=result.success,
            message=result.message,
            data={
                "miner_id": result.miner_id,
                "compute_resource_ids": result.compute_resource_ids
            } if result.success else None
        )
    except Exception as e:
        logger.error(f"Error registering miner: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to register miner: {str(e)}")

# Add Bittensor registration endpoint
@miner_router.post("/register-bittensor", response_model=MinerResponse)
async def register_with_bittensor(
    request: Request,
    registration_module: RegistrationModule = Depends(get_registration_module)
):
    """
    Register an existing miner with Bittensor network
    """
    try:
        # Check encryption if required
        if USE_ENCRYPTION and not request.headers.get("x-use-encryption") == "true":
            return MinerResponse(
                success=False,
                message="Encryption required for this endpoint"
            )
        
        # Get request body
        body = await request.json()
        
        # Create registration request from body and use the module
        reg_request = BittensorRegistrationRequest(**body)
        result = await registration_module.register_with_bittensor(reg_request)
        
        return MinerResponse(
            success=result.success,
            message=result.message,
            data={
                "miner_id": result.miner_id,
                "bittensor_details": result.bittensor_details.dict() if result.bittensor_details else None
            }
        )
    except Exception as e:
        logger.error(f"Error registering with Bittensor: {str(e)}", exc_info=True)
        return MinerResponse(success=False, message=f"Failed to register with Bittensor: {str(e)}")

# Update miner details endpoint
@miner_router.put("/miners/{miner_id}", response_model=MinerUpdateResponse)
async def update_miner_details(
    miner_id: str,
    request: Request,
    service_key: Optional[str] = Header(None, alias="service-key"),
    x_use_encryption: Optional[str] = Header(None),
    registration_module: RegistrationModule = Depends(get_registration_module)
):
    """
    Update miner details across multiple collections (miner, compute resources, bittensor).
    
    This endpoint requires service-key authentication and supports encrypted requests.
    Updates can be applied to:
    - Miner basic information (name, location, description, etc.)
    - Compute resources (will replace existing resources)
    - Bittensor network information (hotkey, coldkey, subnet_uid, etc.)
    """
    try:
        # Check for service key authentication
        from src.services.service_registry import service_registry
        service_name = request.headers.get("service-name")
        
        if not service_name or not service_key:
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": "Authentication failed: Service name and key required"
                }
            )
        
        # Verify the service key
        if not service_registry.verify_service_key(service_name, service_key):
            return JSONResponse(
                status_code=401,
                content={
                    "success": False,
                    "message": "Authentication failed: Invalid service key"
                }
            )
        
        # Check encryption if required
        if USE_ENCRYPTION and not request.headers.get("x-use-encryption") == "true":
            return MinerUpdateResponse(
                success=False,
                message="Encryption required for this endpoint",
                miner_id=miner_id,
                miner_updated=False
            )
        
        # Get request body
        body = await request.json()
        
        # Create update request from body and use the module
        update_request = MinerUpdateRequest(**body)
        result = await registration_module.update_miner_details(miner_id, update_request)
        
        return result
        
    except Exception as e:
        logger.error(f"Error updating miner {miner_id}: {str(e)}", exc_info=True)
        return MinerUpdateResponse(
            success=False,
            message=f"Failed to update miner details: {str(e)}",
            miner_id=miner_id,
            miner_updated=False
        ) 