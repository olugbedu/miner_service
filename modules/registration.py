import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

# Import the gateway client
from ..gateway_client import \
    API_URL as GATEWAY_API_URL  # For logging/debug if needed
from ..gateway_client import MinerServiceGatewayClient
from ..models import BittensorMiner  # Keep ComputeResource for type hinting
from ..models import (AddComputeResourcesRequest, AddComputeResourcesResponse,
                      BaseMinerRegistrationRequest,
                      BaseMinerRegistrationResponse, BittensorNetwork,
                      BittensorRegistrationRequest,
                      BittensorRegistrationResponse, ComputeResource, Miner,
                      MinerRegistrationRequest, MinerRegistrationResponse,
                      MinerUpdateRequest, MinerUpdateResponse,
                      UnifiedRegistrationRequest, UnifiedRegistrationResponse)

# Removed direct Firebase imports:
# import firebase_admin
# from firebase_admin import credentials, firestore


class DateTimeEncoder(json.JSONEncoder):
    """Custom JSON encoder that handles datetime objects by converting them to ISO format strings."""
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        return super().default(obj)


logger = logging.getLogger(__name__)

class RegistrationModule:
    """
    Module for handling miner registration, including integration with Bittensor.
    Provides functionality for registering miners, registering existing miners with Bittensor,
    and a unified process for doing both in one step.
    All data operations are performed via the Interface Gateway.
    """
    
    def __init__(self, gateway_client: Optional[MinerServiceGatewayClient] = None, service_api_endpoint: Optional[str] = None):
        """
        Initialize the Registration Module with a MinerServiceGatewayClient.
        
        Args:
            gateway_client: Optional MinerServiceGatewayClient instance. 
                            If not provided, a new one will be instantiated.
            service_api_endpoint: The API endpoint of this miner_service itself,
                                  passed to the gateway_client for registration.
        """
        self.client = gateway_client if gateway_client else MinerServiceGatewayClient(service_api_endpoint=service_api_endpoint)
        # The actual registration of miner_service with the gateway should be handled
        # at the main entry point of the miner_service application (e.g., in its main.py or app startup).
        # Here, we assume the client will handle its registration if needed on first call,
        # or that it's already registered.
        self._owns_client = gateway_client is None  # Track if we created our own client
        logger.info("Registration module initialized with MinerServiceGatewayClient.")
        
    # _initialize_db is no longer needed as we don't connect to DB directly.

    async def register_miner(self, request: MinerRegistrationRequest) -> MinerRegistrationResponse:
        """
        Register a new miner with its compute resources directly to Firebase.
        Also creates a Firebase Auth user for authentication.
        
        Args:
            request: Miner registration request containing miner details, compute resources, and auth info
            
        Returns:
            MinerRegistrationResponse with the results of the miner registration
        """
        try:
            logger.info(f"Registering new miner directly to Firebase: {request.name}")
            logger.debug(f"RegistrationModule.register_miner: Incoming request: {request.dict()}")
            
            # 1. Create Firebase Auth user first
            try:
                from src.services.firebase_auth_service import \
                    firebase_auth_service
                
                display_name = request.display_name or request.name
                user_info = await firebase_auth_service.create_user(
                    email=request.email,
                    password=request.password,
                    display_name=display_name
                )
                
                firebase_uid = user_info["uid"]
                logger.info(f"Created Firebase Auth user with UID: {firebase_uid}")
                
            except ValueError as e:
                # Firebase Auth creation failed
                logger.error(f"Firebase Auth user creation failed: {str(e)}")
                return MinerRegistrationResponse(
                    success=False,
                    message=f"Failed to create user account: {str(e)}",
                    miner_id="",
                    compute_resource_ids=[],
                    firebase_uid=None,
                    email=None
                )
            except Exception as e:
                logger.error(f"Unexpected error creating Firebase Auth user: {str(e)}")
                return MinerRegistrationResponse(
                    success=False,
                    message=f"Failed to create user account: {str(e)}",
                    miner_id="",
                    compute_resource_ids=[],
                    firebase_uid=None,
                    email=None
                )
            
            # 2. Create Compute Resources directly in Firebase
            try:
                from src.services.firebase_service import firebase_service
                
                compute_resource_ids = []
                created_compute_resources_data = []

                logger.debug(f"RegistrationModule.register_miner: Processing {len(request.compute_resources)} compute resources.")
                for i, cr_model in enumerate(request.compute_resources):
                    cr_data_to_create = cr_model.dict(exclude_unset=True) 
                    cr_data_to_create["created_at"] = datetime.utcnow().isoformat()
                    cr_data_to_create["updated_at"] = datetime.utcnow().isoformat()
                    cr_data_to_create["owner_firebase_uid"] = firebase_uid  # Link to owner
                    # Ensure deployment_status is included (use default if not set)
                    if "deployment_status" not in cr_data_to_create:
                        cr_data_to_create["deployment_status"] = "inactive"
                    
                    logger.debug(f"RegistrationModule.register_miner: Creating compute resource #{i+1} directly in Firebase: {cr_data_to_create.get('resource_type', 'N/A')}")
                    
                    # Create directly in Firebase
                    resource_id = await firebase_service.create_document("compute_resources", cr_data_to_create)

                    if resource_id:
                        compute_resource_ids.append(resource_id)
                        cr_data_to_create['id'] = resource_id 
                        created_compute_resources_data.append(cr_data_to_create)
                        logger.debug(f"RegistrationModule.register_miner: Successfully created compute resource with ID: {resource_id} directly in Firebase.")
                    else:
                        error_msg = f"Failed to create compute resource: {cr_model.resource_type} in Firebase"
                        logger.error(error_msg)
                        
                        # Clean up Firebase user since compute resource creation failed
                        try:
                            await firebase_auth_service.delete_user(firebase_uid)
                            logger.info(f"Cleaned up Firebase Auth user {firebase_uid} after compute resource creation failure")
                        except Exception as cleanup_error:
                            logger.error(f"Failed to cleanup Firebase Auth user {firebase_uid}: {cleanup_error}")
                        
                        return MinerRegistrationResponse(
                            success=False,
                            message=error_msg,
                            miner_id="",
                            compute_resource_ids=[],
                            firebase_uid=None,
                            email=None
                        )

                logger.debug("RegistrationModule.register_miner: Finished creating compute resources. Proceeding to create miner document.")
                
                # 3. Create Miner document with references to compute resource IDs and Firebase UID directly in Firebase
                miner_data_to_create = {
                    "name": request.name,
                    "location": request.location,
                    "description": request.description,
                    "os_name": request.os_name,
                    "os_version": request.os_version,
                    "manufacturer": request.manufacturer,
                    "product_id": request.product_id,
                    "compute_resources": compute_resource_ids, 
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat(),
                    "status": "active",
                    # Firebase Auth integration
                    "firebase_uid": firebase_uid,
                    "email": request.email,
                    "display_name": display_name
                }
                
                logger.debug(f"RegistrationModule.register_miner: Creating miner document directly in Firebase: {miner_data_to_create.get('name')}")
                miner_id = await firebase_service.create_document("miners", miner_data_to_create)

                if miner_id:
                    logger.info(f"Successfully registered miner with ID: {miner_id} directly in Firebase.")

                    return MinerRegistrationResponse(
                        success=True,
                        message=f"Miner and user account registered successfully with ID: {miner_id}",
                        miner_id=miner_id,
                        compute_resource_ids=compute_resource_ids,
                        firebase_uid=firebase_uid,
                        email=request.email,
                        server_public_key=None 
                    )
                else:
                    # Miner creation failed, clean up Firebase user
                    try:
                        await firebase_auth_service.delete_user(firebase_uid)
                        logger.info(f"Cleaned up Firebase Auth user {firebase_uid} after miner creation failure")
                    except Exception as cleanup_error:
                        logger.error(f"Failed to cleanup Firebase Auth user {firebase_uid}: {cleanup_error}")
                    
                    error_msg = f"Failed to create miner in Firebase"
                    logger.error(error_msg)
                    logger.warning(f"Miner creation failed. Compute resources {compute_resource_ids} were created but may need cleanup.")
                    return MinerRegistrationResponse(
                        success=False,
                        message=error_msg,
                        miner_id="",
                        compute_resource_ids=compute_resource_ids,
                        firebase_uid=None,
                        email=None
                    )
                    
            except Exception as e:
                # Firebase operations failed, clean up Firebase user
                try:
                    await firebase_auth_service.delete_user(firebase_uid)
                    logger.info(f"Cleaned up Firebase Auth user {firebase_uid} after Firebase error")
                except Exception as cleanup_error:
                    logger.error(f"Failed to cleanup Firebase Auth user {firebase_uid}: {cleanup_error}")
                
                logger.error(f"Error in Firebase operations: {str(e)}")
                return MinerRegistrationResponse(
                    success=False,
                    message=f"Failed to register miner in Firebase: {str(e)}",
                    miner_id="",
                    compute_resource_ids=[],
                    firebase_uid=None,
                    email=None
                )
            
        except Exception as e:
            logger.error(f"Error registering miner directly to Firebase: {str(e)}", exc_info=True)
            return MinerRegistrationResponse(
                success=False,
                message=f"Failed to register miner: {str(e)}",
                miner_id="",
                compute_resource_ids=[],
                firebase_uid=None,
                email=None
            )

    async def base_register_miner(self, request: BaseMinerRegistrationRequest) -> BaseMinerRegistrationResponse:
        """
        Register a new miner without compute resources directly to Firebase.
        Also creates a Firebase Auth user for authentication using name and password.
        
        Args:
            request: BaseMinerRegistrationRequest containing miner details and auth info.
            
        Returns:
            BaseMinerRegistrationResponse with the results of the miner registration.
        """
        try:
            logger.info(f"Registering new base miner directly to Firebase: {request.name}")
            
            # 1. Create Firebase Auth user first
            try:
                from src.services.firebase_auth_service import \
                    firebase_auth_service
                
                user_info = await firebase_auth_service.create_user(
                    name=request.name,
                    password=request.password,
                    location=request.location
                )
                
                firebase_uid = user_info["uid"]
                logger.info(f"Created Firebase Auth user with UID: {firebase_uid}")
                
            except ValueError as e:
                # Firebase Auth creation failed
                logger.error(f"Firebase Auth user creation failed: {str(e)}")
                return BaseMinerRegistrationResponse(
                    success=False,
                    message=f"Failed to create user account: {str(e)}",
                    miner_id="",
                    miner_name=None
                )
            except Exception as e:
                logger.error(f"Unexpected error creating Firebase Auth user: {str(e)}")
                return BaseMinerRegistrationResponse(
                    success=False,
                    message=f"Failed to create user account: {str(e)}",
                    miner_id="",
                    miner_name=None
                )
            
            # 2. Create the miner document directly in Firebase
            try:
                from src.services.firebase_service import firebase_service
                
                miner_data_to_create = {
                    "name": user_info["name"],  # Use the final unique name
                    "original_name": user_info.get("original_name"),  # Store original requested name
                    "location": request.location,
                    "description": request.description,
                    "os_name": request.os_name,
                    "os_version": request.os_version,
                    "manufacturer": request.manufacturer,
                    "product_id": request.product_id,
                    "compute_resources": [],  # No compute resources initially
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat(),
                    "status": "pending_verification",  # Default status
                    # Firebase Auth integration
                    "firebase_uid": firebase_uid
                }
                
                logger.debug(f"Creating miner document directly in Firebase: {miner_data_to_create}")
                miner_id = await firebase_service.create_document("miners", miner_data_to_create)
                
                if miner_id:
                    logger.info(f"Successfully registered base miner with ID: {miner_id} directly in Firebase.")
                    
                    # Prepare response message
                    final_name = user_info["name"]
                    original_name = user_info.get("original_name", request.name)
                    name_was_modified = user_info.get("name_was_modified", False)
                    
                    if name_was_modified:
                        message = f"Base miner and user account registered successfully with ID: {miner_id}. Username was changed from '{original_name}' to '{final_name}' to ensure uniqueness."
                    else:
                        message = f"Base miner and user account registered successfully with ID: {miner_id}"
                    
                    return BaseMinerRegistrationResponse(
                        success=True,
                        message=message,
                        miner_id=miner_id,
                        miner_name=final_name,
                        server_public_key=None 
                    )
                else:
                    # Miner creation failed, clean up Firebase user
                    try:
                        await firebase_auth_service.delete_user(firebase_uid)
                        logger.info(f"Cleaned up Firebase Auth user {firebase_uid} after miner creation failure")
                    except Exception as cleanup_error:
                        logger.error(f"Failed to cleanup Firebase Auth user {firebase_uid}: {cleanup_error}")
                    
                    return BaseMinerRegistrationResponse(
                        success=False,
                        message="Failed to create miner in Firebase",
                        miner_id="",
                        miner_name=None
                    )
                    
            except Exception as e:
                # Firebase miner creation failed, clean up Firebase user
                try:
                    await firebase_auth_service.delete_user(firebase_uid)
                    logger.info(f"Cleaned up Firebase Auth user {firebase_uid} after Firebase error")
                except Exception as cleanup_error:
                    logger.error(f"Failed to cleanup Firebase Auth user {firebase_uid}: {cleanup_error}")
                
                logger.error(f"Error creating miner in Firebase: {str(e)}")
                return BaseMinerRegistrationResponse(
                    success=False,
                    message=f"Failed to create miner in Firebase: {str(e)}",
                    miner_id="",
                    miner_name=None
                )
                
        except Exception as e:
            logger.error(f"Error registering base miner directly to Firebase: {str(e)}", exc_info=True)
            return BaseMinerRegistrationResponse(
                success=False,
                message=f"Failed to register base miner: {str(e)}",
                miner_id="",
                miner_name=None
            )

    async def add_compute_resources(self, miner_id: str, request: AddComputeResourcesRequest) -> AddComputeResourcesResponse:
        """
        Add compute resources to an existing miner directly in Firebase.
        
        Args:
            miner_id: The ID of the miner to add resources to.
            request: AddComputeResourcesRequest containing the list of compute resources.
            
        Returns:
            AddComputeResourcesResponse with the results of the operation.
        """
        try:
            logger.info(f"Adding compute resources to miner {miner_id} directly in Firebase.")

            # Import Firebase service
            from src.services.firebase_service import firebase_service

            # 1. Check if miner exists in Firebase
            miner_doc = None
            max_retries = 3
            retry_delay = 1  # seconds
            
            for attempt in range(max_retries):
                try:
                    miner_doc = await firebase_service.get_document("miners", miner_id)
                    if miner_doc:
                        break
                    else:
                        logger.warning(f"Miner {miner_id} not found in Firebase on attempt {attempt + 1}/{max_retries}")
                        if attempt < max_retries - 1:
                            await asyncio.sleep(retry_delay)
                except Exception as e:
                    logger.warning(f"Error checking miner {miner_id} in Firebase on attempt {attempt + 1}/{max_retries}: {str(e)}")
                    if attempt < max_retries - 1:
                        await asyncio.sleep(retry_delay)
            
            # If we still can't find the miner after retries, return error
            if not miner_doc:
                logger.error(f"Miner {miner_id} not found in Firebase after {max_retries} attempts.")
                return AddComputeResourcesResponse(
                    success=False,
                    message=f"Miner with ID {miner_id} not found",
                    miner_id=miner_id,
                    added_compute_resource_ids=[]
                )

            current_compute_resource_ids = miner_doc.get("compute_resources", [])
            if not isinstance(current_compute_resource_ids, list):
                current_compute_resource_ids = []

            # 2. Create Compute Resources directly in Firebase
            added_resource_ids = []
            for cr_model in request.compute_resources:
                cr_data_to_create = cr_model.dict(exclude_unset=True)
                cr_data_to_create["created_at"] = datetime.utcnow().isoformat()
                cr_data_to_create["updated_at"] = datetime.utcnow().isoformat()
                # Link back to miner and owner
                cr_data_to_create["miner_id"] = miner_id
                cr_data_to_create["owner_firebase_uid"] = miner_doc.get("firebase_uid")
                # Ensure deployment_status is included (use default if not set)
                if "deployment_status" not in cr_data_to_create:
                    cr_data_to_create["deployment_status"] = "inactive"
                
                # Create directly in Firebase
                resource_id = await firebase_service.create_document("compute_resources", cr_data_to_create)
                
                if resource_id:
                    added_resource_ids.append(resource_id)
                    logger.debug(f"Successfully created compute resource with ID: {resource_id} for miner {miner_id} in Firebase.")
                else:
                    error_msg = f"Failed to create compute resource: {cr_model.resource_type} {getattr(cr_model, 'name', '')} in Firebase"
                    logger.error(error_msg)
                    return AddComputeResourcesResponse(
                        success=False,
                        message=error_msg,
                        miner_id=miner_id,
                        added_compute_resource_ids=added_resource_ids # Return partially added ones
                    )
            
            if not added_resource_ids:
                logger.info(f"No compute resources were provided or created for miner {miner_id}.")
                return AddComputeResourcesResponse(
                    success=True,
                    message="No new compute resources were added.",
                    miner_id=miner_id,
                    added_compute_resource_ids=[]
                )

            # 3. Update Miner document with new compute resource IDs in Firebase
            updated_compute_resource_list = current_compute_resource_ids + added_resource_ids
            # Remove duplicates if any, though typically new IDs shouldn't conflict
            updated_compute_resource_list = list(set(updated_compute_resource_list))

            miner_update_payload = {
                "compute_resources": updated_compute_resource_list,
                "updated_at": datetime.utcnow().isoformat()
            }
            
            # Try to update the miner with retry mechanism
            update_success = False
            for attempt in range(max_retries):
                try:
                    update_result = await firebase_service.update_document("miners", miner_id, miner_update_payload)
                    if update_result:
                        update_success = True
                        break
                    else:
                        logger.warning(f"Failed to update miner {miner_id} in Firebase on attempt {attempt + 1}/{max_retries}")
                        if attempt < max_retries - 1:
                            await asyncio.sleep(retry_delay)
                except Exception as e:
                    logger.warning(f"Error updating miner {miner_id} in Firebase on attempt {attempt + 1}/{max_retries}: {str(e)}")
                    if attempt < max_retries - 1:
                        await asyncio.sleep(retry_delay)
            
            if update_success:
                logger.info(f"Successfully added {len(added_resource_ids)} compute resources to miner {miner_id} in Firebase.")
                return AddComputeResourcesResponse(
                    success=True,
                    message=f"Successfully added {len(added_resource_ids)} compute resources to miner {miner_id}",
                    miner_id=miner_id,
                    added_compute_resource_ids=added_resource_ids
                )
            else:
                # Even if miner update failed, the compute resources were created
                logger.warning(f"Compute resources were created but failed to link them to miner {miner_id} in Firebase. You may need to manually update the miner.")
                return AddComputeResourcesResponse(
                    success=True,  # Partial success - resources created
                    message=f"Created {len(added_resource_ids)} compute resources but failed to link them to miner {miner_id}. Resources created with IDs: {added_resource_ids}",
                    miner_id=miner_id,
                    added_compute_resource_ids=added_resource_ids
                )

        except Exception as e:
            logger.error(f"Error adding compute resources to miner {miner_id} in Firebase: {str(e)}", exc_info=True)
            return AddComputeResourcesResponse(
                success=False,
                message=f"Failed to add compute resources: {str(e)}",
                miner_id=miner_id,
                added_compute_resource_ids=[]
            )

    async def register_with_bittensor(self, request: BittensorRegistrationRequest) -> BittensorRegistrationResponse:
        """
        Register an existing miner with the Bittensor network via the Interface Gateway.
        """
        try:
            logger.info(f"Registering miner {request.miner_id} with Bittensor (subnet: {request.subnet_uid}) via gateway.")

            # Check if miner exists
            miner_doc = await self.client.get_miner(request.miner_id)
            if not miner_doc:
                logger.warning(f"Miner with ID {request.miner_id} not found via gateway.")
                return BittensorRegistrationResponse(
                    success=False,
                    message=f"Miner with ID {request.miner_id} not found.",
                    miner_id=request.miner_id
                )
            
            # Placeholder for checking existing Bittensor registration - see previous comments
            # For now, we proceed with creation, assuming gateway/DB handles duplicates if needed.

            # Create Bittensor registration data
            bittensor_network_data = BittensorNetwork(
                subnet_uid=request.subnet_uid,
                hotkey=request.hotkey,
                coldkey=request.coldkey,
                registration_block=None, 
                stake=0.0 
            ).dict()
            
            bittensor_miner_data = BittensorMiner(
                miner_id=request.miner_id,
                network_info=bittensor_network_data, 
                registration_time=datetime.utcnow(),
                last_updated=datetime.utcnow(),
                miner_uid=request.miner_uid 
            ).dict()

            logger.debug(f"Attempting to create bittensor_miner record for miner_id: {request.miner_id}")
            response = await self.client._request("POST", "bittensor_miners", payload=bittensor_miner_data)

            if response and response.get("doc_id"): 
                created_bittensor_miner_data = {**bittensor_miner_data, "id": response.get("doc_id")}
                created_bittensor_miner = BittensorMiner(**created_bittensor_miner_data)
                logger.info(f"Successfully registered miner {request.miner_id} with Bittensor (doc_id: {response.get('doc_id')}).")
                return BittensorRegistrationResponse(
                    success=True,
                    message="Successfully registered with Bittensor network via gateway.",
                    miner_id=request.miner_id,
                    bittensor_details=created_bittensor_miner
                )
            else:
                error_msg = f"Failed to create Bittensor registration for miner {request.miner_id} via gateway. Response: {response}"
                logger.error(error_msg)
                return BittensorRegistrationResponse(
                    success=False,
                    message=error_msg,
                    miner_id=request.miner_id
                )

        except Exception as e:
            logger.error(f"Error registering with Bittensor via gateway: {str(e)}", exc_info=True)
            return BittensorRegistrationResponse(
                success=False,
                message=f"Failed to register with Bittensor: {str(e)}",
                miner_id=request.miner_id
            )

    async def unified_registration(self, request: UnifiedRegistrationRequest) -> UnifiedRegistrationResponse:
        """
        Register a miner and then register it with Bittensor, all via the Interface Gateway.
        """
        try:
            logger.info(f"Starting unified registration for miner: {request.name} via gateway.")

            # Step 1: Register the miner (base registration)
            miner_registration_payload = MinerRegistrationRequest(
                name=request.name,
                location=request.location,
                description=request.description,
                compute_resources=request.compute_resources,
                os_name=request.os_name,
                os_version=request.os_version,
                manufacturer=request.manufacturer,
                product_id=request.product_id,
                api_endpoint=request.miner_api_endpoint 
            )
            miner_reg_response = await self.register_miner(miner_registration_payload)

            if not miner_reg_response.success or not miner_reg_response.miner_id:
                logger.error(f"Unified registration failed at miner registration step: {miner_reg_response.message}")
                return UnifiedRegistrationResponse(
                    success=False,
                    message=f"Miner registration failed: {miner_reg_response.message}",
                    miner_id=None,
                    miner_registered=False,
                    miner_message=miner_reg_response.message,
                    bittensor_registered=False,
                    bittensor_message="Not attempted due to miner registration failure."
                )
            
            miner_id = miner_reg_response.miner_id
            logger.info(f"Miner part of unified registration successful. Miner ID: {miner_id}")

            # Step 2: Register with Bittensor
            bittensor_registration_payload = BittensorRegistrationRequest(
                miner_id=miner_id,
                subnet_uid=request.subnet_uid,
                hotkey=request.hotkey,
                coldkey=request.coldkey,
                miner_uid=request.miner_uid
            )
            bittensor_reg_response = await self.register_with_bittensor(bittensor_registration_payload)

            # Step 3: Compile unified response
            final_success = miner_reg_response.success and bittensor_reg_response.success
            message = "Unified registration completed."
            if not final_success:
                message = "Unified registration completed with one or more failures."
            
            logger.info(f"Unified registration for {miner_id} result: Miner success: {miner_reg_response.success}, Bittensor success: {bittensor_reg_response.success}")

            return UnifiedRegistrationResponse(
                success=final_success,
                message=message,
                miner_id=miner_id,
                compute_resource_ids=miner_reg_response.compute_resource_ids,
                miner_registered=miner_reg_response.success,
                miner_message=miner_reg_response.message,
                bittensor_registered=bittensor_reg_response.success,
                bittensor_message=bittensor_reg_response.message,
                bittensor_details=bittensor_reg_response.bittensor_details,
                server_public_key=miner_reg_response.server_public_key
            )

        except Exception as e:
            logger.error(f"Critical error during unified registration: {str(e)}", exc_info=True)
            return UnifiedRegistrationResponse(
                success=False,
                message=f"Unified registration failed due to an unexpected error: {str(e)}",
                miner_id=None, 
                miner_registered=False, 
                miner_message=f"Exception: {str(e)}",
                bittensor_registered=False,
                bittensor_message=f"Not attempted or failed due to exception: {str(e)}"
            )

    async def get_miner_with_bittensor_details(self, miner_id: str) -> Dict[str, Any]:
        """
        Get combined information about a miner, including its compute resources and
        Bittensor registration if available, all via the Interface Gateway.
        
        Args:
            miner_id: ID of the miner to retrieve
            
        Returns:
            Dictionary containing miner details, compute resources, and Bittensor registration.
            Returns {"success": False, "message": ...} on failure.
        """
        try:
            logger.info(f"Fetching details for miner {miner_id} via gateway.")
            # Get base miner details
            miner_data = await self.client.get_miner(miner_id)
            if not miner_data:
                logger.warning(f"Miner {miner_id} not found via gateway.")
                return {"success": False, "message": f"Miner {miner_id} not found"}
            
            # Get compute resources referenced by the miner
            compute_resources_data = []
            if miner_data.get("compute_resources") and isinstance(miner_data["compute_resources"], list):
                for resource_id in miner_data["compute_resources"]:
                    if isinstance(resource_id, str): # Ensure it's an ID string
                        resource_doc = await self.client.get_compute_resource(resource_id)
                        if resource_doc:
                            compute_resources_data.append(resource_doc)
                        else:
                            logger.warning(f"Compute resource {resource_id} for miner {miner_id} not found.")
                    elif isinstance(resource_id, dict) and "id" in resource_id: # If gateway returns full objects already
                        compute_resources_data.append(resource_id)
            
            miner_data['compute_resources_details'] = compute_resources_data # Add resolved details
            
            # Get Bittensor registration if available
            # This assumes the gateway client has a method to list/query bittensor_miners by miner_id.
            # Example: list_documents("bittensor_miners", params={"filter_query": json.dumps({"miner_id": miner_id})})
            # Let's assume a method list_bittensor_registrations exists or is added to the client.
            
            # Placeholder: Replace with actual call to gateway client for bittensor_miners
            # For example, if your client has list_documents method:
            # query_params_bt = {"filter_query": json.dumps({"miner_id": miner_id, "_limit": 1})} # Limit 1 if only one expected
            # bittensor_registrations = await self.client.list_documents("bittensor_miners", params=query_params_bt)
            # For now, making a direct _request call for structure
            query_params_bt = {"filter_query": json.dumps({"miner_id": miner_id})}
            bittensor_registrations_response = await self.client._request("GET", "bittensor_miners", params=query_params_bt)
            
            bittensor_data = None
            if bittensor_registrations_response and isinstance(bittensor_registrations_response, list) and len(bittensor_registrations_response) > 0:
                # Assuming the response is a list of bittensor_miner documents
                # And we take the first one if multiple (though ideally miner_id is unique link)
                bittensor_doc_raw = bittensor_registrations_response[0]
                
                # Convert datetime objects to ISO format strings
                if isinstance(bittensor_doc_raw.get('registration_time'), datetime):
                    bittensor_doc_raw['registration_time'] = bittensor_doc_raw['registration_time'].isoformat()
                if isinstance(bittensor_doc_raw.get('last_updated'), datetime):
                    bittensor_doc_raw['last_updated'] = bittensor_doc_raw['last_updated'].isoformat()
                
                # Ensure the data conforms to the BittensorMiner model
                try:
                    # Create a new dictionary for BittensorMiner to avoid modifying the original
                    # if it has extra fields not in the model.
                    # Only include fields that are part of BittensorNetwork if network_info is present
                    network_info_data = bittensor_doc_raw.get("network_info", {})
                    
                    # Construct BittensorNetwork ensuring all its fields are present, defaulting if necessary
                    # This assumes BittensorNetwork model has appropriate defaults or all fields are always present in network_info_data
                    # For simplicity, we directly use network_info_data if it's a dict.
                    # A more robust approach would be to validate/parse network_info_data against BittensorNetwork model.

                    bt_miner_payload = {
                        "miner_id": bittensor_doc_raw.get("miner_id"),
                        "network_info": BittensorNetwork(**network_info_data) if isinstance(network_info_data, dict) else network_info_data,
                        "registration_time": bittensor_doc_raw.get("registration_time"),
                        "last_updated": bittensor_doc_raw.get("last_updated"),
                        "metrics": bittensor_doc_raw.get("metrics"),
                        "settings": bittensor_doc_raw.get("settings", {}), # Default to empty dict for settings
                        "miner_uid": bittensor_doc_raw.get("miner_uid")
                    }
                    # Remove None values so Pydantic uses defaults or marks as not set
                    bt_miner_payload_cleaned = {k: v for k, v in bt_miner_payload.items() if v is not None}

                    bittensor_data_model = BittensorMiner(**bt_miner_payload_cleaned)
                    bittensor_data = bittensor_data_model.dict() # Convert back to dict for consistent return type
                    logger.info(f"Found and parsed Bittensor registration for miner {miner_id}.")
                except Exception as e:
                    logger.error(f"Failed to parse bittensor_doc for miner {miner_id} into BittensorMiner model: {e}", exc_info=True)
                    logger.error(f"Raw bittensor_doc was: {json.dumps(bittensor_doc_raw, indent=2, cls=DateTimeEncoder)}")
                    bittensor_data = bittensor_doc_raw # Fallback to raw if parsing fails
            else:
                logger.info(f"No Bittensor registration found for miner {miner_id}.")
            
            # Convert datetime fields in miner_data to ISO format strings
            if isinstance(miner_data.get('created_at'), datetime):
                miner_data['created_at'] = miner_data['created_at'].isoformat()
            if isinstance(miner_data.get('updated_at'), datetime):
                miner_data['updated_at'] = miner_data['updated_at'].isoformat()
            
            # Combine and return results
            return {
                "success": True,
                "miner": miner_data,
                "has_bittensor_registration": bittensor_data is not None,
                "bittensor_registration": bittensor_data
            }
            
        except Exception as e:
            logger.error(f"Error retrieving miner {miner_id} details via gateway: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error retrieving miner details: {str(e)}"}

    async def update_miner_details(self, miner_id: str, update_request: MinerUpdateRequest) -> MinerUpdateResponse:
        """
        Update miner details across multiple collections (miner, compute_resources, bittensor_miners).
        
        Args:
            miner_id: ID of the miner to update
            update_request: MinerUpdateRequest containing the updates to apply
            
        Returns:
            MinerUpdateResponse with the results of the update operations
        """
        try:
            logger.info(f"Starting update for miner {miner_id} via gateway.")
            
            # Check if miner exists first
            miner_data = await self.client.get_miner(miner_id)
            if not miner_data:
                logger.warning(f"Miner {miner_id} not found for update.")
                return MinerUpdateResponse(
                    success=False,
                    message=f"Miner with ID {miner_id} not found",
                    miner_id=miner_id,
                    miner_updated=False
                )
            
            # Track update results
            miner_updated = False
            compute_resources_updated = []
            bittensor_updated = False
            miner_message = None
            compute_resources_message = None
            bittensor_message = None
            
            # 1. Update miner basic information
            miner_updates = {}
            if update_request.name is not None:
                miner_updates["name"] = update_request.name
            if update_request.location is not None:
                miner_updates["location"] = update_request.location
            if update_request.description is not None:
                miner_updates["description"] = update_request.description
            if update_request.status is not None:
                miner_updates["status"] = update_request.status.value if hasattr(update_request.status, 'value') else update_request.status
            if update_request.reason is not None:
                miner_updates["reason"] = update_request.reason
            if update_request.os_name is not None:
                miner_updates["os_name"] = update_request.os_name
            if update_request.os_version is not None:
                miner_updates["os_version"] = update_request.os_version
            if update_request.manufacturer is not None:
                miner_updates["manufacturer"] = update_request.manufacturer
            if update_request.product_id is not None:
                miner_updates["product_id"] = update_request.product_id
            if update_request.api_endpoint is not None:
                miner_updates["api_endpoint"] = update_request.api_endpoint
            
            if miner_updates:
                miner_updates["updated_at"] = datetime.utcnow().isoformat()
                logger.debug(f"Updating miner {miner_id} with data: {miner_updates}")
                miner_update_response = await self.client.update_miner(miner_id, miner_updates)
                if miner_update_response:
                    miner_updated = True
                    miner_message = "Miner information updated successfully"
                    logger.info(f"Successfully updated miner {miner_id}")
                else:
                    miner_message = "Failed to update miner information"
                    logger.error(f"Failed to update miner {miner_id}")
            else:
                miner_message = "No miner updates provided"
                logger.debug(f"No miner updates provided for {miner_id}")
            
            # 2. Update compute resources
            if update_request.compute_resources or update_request.compute_resource_updates or update_request.force_compute_resources_update:
                logger.debug(f"Updating compute resources for miner {miner_id}")
                current_compute_resources = miner_data.get("compute_resources", [])
                
                new_compute_resource_ids = []
                
                # Handle full compute resources replacement
                if update_request.compute_resources:
                    logger.debug(f"Performing full compute resources replacement")
                    # For full replacement, we'll replace existing compute resources
                    for i, cr_model in enumerate(update_request.compute_resources):
                        cr_data = cr_model.dict(exclude_unset=True)
                        cr_data["updated_at"] = datetime.utcnow().isoformat()
                        
                        # If compute resource has an ID, update it; otherwise create new one
                        if cr_model.id and cr_model.id in current_compute_resources:
                            # Update existing compute resource
                            update_response = await self.client.update_compute_resource(cr_model.id, cr_data)
                            if update_response:
                                compute_resources_updated.append(cr_model.id)
                                new_compute_resource_ids.append(cr_model.id)
                                logger.debug(f"Updated compute resource {cr_model.id}")
                            else:
                                logger.error(f"Failed to update compute resource {cr_model.id}")
                        else:
                            # Create new compute resource
                            cr_data["created_at"] = datetime.utcnow().isoformat()
                            create_response = await self.client.create_compute_resource(cr_data)
                            if create_response and create_response.get("doc_id"):
                                new_resource_id = create_response["doc_id"]
                                compute_resources_updated.append(new_resource_id)
                                new_compute_resource_ids.append(new_resource_id)
                                logger.debug(f"Created new compute resource {new_resource_id}")
                            else:
                                logger.error(f"Failed to create compute resource {i}")
                    
                    # Update miner's compute_resources list
                    if new_compute_resource_ids:
                        miner_cr_update = {"compute_resources": new_compute_resource_ids, "updated_at": datetime.utcnow().isoformat()}
                        await self.client.update_miner(miner_id, miner_cr_update)
                        compute_resources_message = f"Replaced with {len(compute_resources_updated)} compute resources"
                    else:
                        compute_resources_message = "No compute resources were updated during replacement"
                
                # Handle partial compute resource updates
                elif update_request.compute_resource_updates:
                    logger.debug(f"Performing partial compute resources updates")
                    for cr_update in update_request.compute_resource_updates:
                        if cr_update.id and cr_update.id in current_compute_resources:
                            # Update specific fields of existing compute resource
                            cr_update_data = cr_update.dict(exclude_unset=True, exclude={'id'})
                            if cr_update_data:  # Only update if there are actual changes
                                cr_update_data["updated_at"] = datetime.utcnow().isoformat()
                                update_response = await self.client.update_compute_resource(cr_update.id, cr_update_data)
                                if update_response:
                                    compute_resources_updated.append(cr_update.id)
                                    logger.debug(f"Partially updated compute resource {cr_update.id}")
                                else:
                                    logger.error(f"Failed to partially update compute resource {cr_update.id}")
                        else:
                            logger.warning(f"Compute resource {cr_update.id} not found for partial update")
                    
                    compute_resources_message = f"Partially updated {len(compute_resources_updated)} compute resources"
                
                else:
                    # Force update was requested but no new compute resources provided
                    compute_resources_message = "Force update requested but no compute resources provided"
            else:
                compute_resources_message = "No compute resource updates provided"
            
            # 3. Update Bittensor information
            bittensor_fields_to_check = ["subnet_uid", "hotkey", "coldkey", "miner_uid", "bittensor_metrics", "bittensor_settings"]
            has_bittensor_updates = (
                any(getattr(update_request, f, None) is not None for f in bittensor_fields_to_check) or 
                update_request.bittensor_updates or 
                update_request.force_bittensor_update
            )
            
            if has_bittensor_updates:
                query_params_bt = {"filter_query": json.dumps({"miner_id": miner_id})}
                bittensor_registrations_response = await self.client._request("GET", "bittensor_miners", params=query_params_bt)
                
                if bittensor_registrations_response and isinstance(bittensor_registrations_response, list) and len(bittensor_registrations_response) > 0:
                    bittensor_doc = bittensor_registrations_response[0]
                    bittensor_doc_id = bittensor_doc.get("id") or bittensor_doc.get("_id")
                    
                    if bittensor_doc_id:
                        # Prepare the update payload using dot notation for nested fields
                        update_payload_for_bittensor = {}

                        # Apply specific field updates using dot notation for network_info fields
                        if update_request.subnet_uid is not None:
                            update_payload_for_bittensor["network_info.subnet_uid"] = update_request.subnet_uid
                        if update_request.hotkey is not None:
                            update_payload_for_bittensor["network_info.hotkey"] = update_request.hotkey
                        if update_request.coldkey is not None:
                            update_payload_for_bittensor["network_info.coldkey"] = update_request.coldkey

                        # Apply direct miner_uid update if provided
                        if update_request.miner_uid is not None:
                            update_payload_for_bittensor["miner_uid"] = update_request.miner_uid
                        
                        # Apply Bittensor metrics updates
                        if update_request.bittensor_metrics is not None:
                            metrics_dict = update_request.bittensor_metrics.dict(exclude_unset=True)
                            update_payload_for_bittensor["metrics"] = metrics_dict
                        
                        # Apply Bittensor settings updates
                        if update_request.bittensor_settings is not None:
                            update_payload_for_bittensor["settings"] = update_request.bittensor_settings
                        
                        # Apply generic bittensor_updates (top-level fields in bittensor_miners doc)
                        if update_request.bittensor_updates:
                            update_payload_for_bittensor.update(update_request.bittensor_updates)

                        # Always update if force flag is set or if there are actual changes
                        if update_payload_for_bittensor or update_request.force_bittensor_update:
                            update_payload_for_bittensor["last_updated"] = datetime.utcnow().isoformat()
                            logger.debug(f"Sending Bittensor update payload for {bittensor_doc_id}: {json.dumps(update_payload_for_bittensor, indent=2, cls=DateTimeEncoder)}")
                            bittensor_update_response = await self.client.update_bittensor_miner(bittensor_doc_id, update_payload_for_bittensor)
                            if bittensor_update_response:
                                bittensor_updated = True
                                bittensor_message = "Bittensor information updated successfully"
                                logger.info(f"Successfully updated Bittensor registration for miner {miner_id}")
                                # Debug: fetch and log the updated document immediately
                                debug_fetch = await self.client.get_bittensor_miner(bittensor_doc_id)
                                logger.debug(f"Immediately after update, fetched bittensor doc: {json.dumps(debug_fetch, indent=2, cls=DateTimeEncoder) if debug_fetch else 'None'}")
                            else:
                                bittensor_message = "Failed to update Bittensor information"
                                logger.error(f"Failed to update Bittensor registration for miner {miner_id}")
                        else:
                            bittensor_message = "No specific Bittensor changes to apply"
                            logger.info(f"No specific Bittensor changes provided for miner {miner_id}")
                    else:
                        bittensor_message = "Bittensor registration found but no ID available for update"
                        logger.error(f"Bittensor registration found for miner {miner_id} but no ID available")
                else:
                    bittensor_message = "No Bittensor registration found to update"
                    logger.info(f"No Bittensor registration found for miner {miner_id}")
            else:
                bittensor_message = "No Bittensor updates provided in the request"
                logger.debug(f"No Bittensor updates provided in the request for {miner_id}")
            
            # Determine overall success
            overall_success = miner_updated or len(compute_resources_updated) > 0 or bittensor_updated
            overall_message = "Miner details updated successfully" if overall_success else "No updates were applied"
            
            logger.info(f"Update operation for miner {miner_id} completed. Overall success: {overall_success}")
            
            # Fetch updated miner details if the update was successful
            updated_miner_data = None
            if overall_success:
                try:
                    logger.debug(f"Fetching updated miner details for response...")
                    # Get the updated miner details including compute resources and bittensor info
                    updated_details = await self.get_miner_with_bittensor_details(miner_id)
                    logger.debug(f"get_miner_with_bittensor_details returned: success={updated_details.get('success')}")
                    if updated_details.get("success"):
                        updated_miner_data = {
                            "miner": updated_details["miner"],
                            "has_bittensor_registration": updated_details["has_bittensor_registration"],
                            "bittensor_registration": updated_details["bittensor_registration"]
                        }
                        logger.debug(f"Successfully fetched updated miner details for {miner_id}")
                        logger.debug(f"updated_miner_data populated with {len(updated_miner_data)} keys")
                        if updated_details.get("bittensor_registration"):
                            logger.debug(f"Bittensor registration in updated_miner_data: {json.dumps(updated_details['bittensor_registration'], indent=2, cls=DateTimeEncoder)}")
                    else:
                        logger.warning(f"Failed to fetch updated miner details: {updated_details.get('message')}")
                except Exception as e:
                    logger.error(f"Error fetching updated miner details: {str(e)}", exc_info=True)
            else:
                logger.debug(f"Skipping fetch of updated miner details because overall_success={overall_success}")
            
            logger.debug(f"Returning MinerUpdateResponse with updated_miner_data={'present' if updated_miner_data else 'None'}")
            
            return MinerUpdateResponse(
                success=overall_success,
                message=overall_message,
                miner_id=miner_id,
                miner_updated=miner_updated,
                compute_resources_updated=compute_resources_updated,
                bittensor_updated=bittensor_updated,
                miner_message=miner_message,
                compute_resources_message=compute_resources_message,
                bittensor_message=bittensor_message,
                updated_miner_data=updated_miner_data
            )
            
        except Exception as e:
            logger.error(f"Error updating miner {miner_id} details via gateway: {str(e)}", exc_info=True)
            return MinerUpdateResponse(
                success=False,
                message=f"Failed to update miner details: {str(e)}",
                miner_id=miner_id,
                miner_updated=False
            )

    async def cleanup(self):
        """Cleanup resources when the module is done being used"""
        # Only close the session if we created our own client
        if self._owns_client and self.client and hasattr(self.client, 'session') and self.client.session and not self.client.session.closed:
            try:
                await self.client.session.close()
                logger.debug("Closed client session in RegistrationModule cleanup")
            except Exception as e:
                logger.error(f"Error closing client session in RegistrationModule cleanup: {e}")
        
        # Also explicitly clean up any associated resources that might hold references to sessions
        # This helps the garbage collector release resources more effectively
        if hasattr(self, 'client'):
            self.client = None 