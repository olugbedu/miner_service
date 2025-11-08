import asyncio
import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

# Import aiohttp for exception handling
import aiohttp
from aiohttp import ClientResponseError

# Import the gateway client
from ..gateway_client import MinerServiceGatewayClient
# Models are used for type hinting and data structure understanding
from ..models import BittensorMiner, ComputeResource, Miner

logger = logging.getLogger(__name__)

class QueryModule:
    """
    Module for fetching miner records via the Interface Gateway.
    Provides functionality for retrieving miners, their compute resources,
    and associated Bittensor registrations.
    """
    
    def __init__(self, gateway_client: Optional[MinerServiceGatewayClient] = None, service_api_endpoint: Optional[str] = None):
        """
        Initialize the Query Module with a MinerServiceGatewayClient.
        
        Args:
            gateway_client: Optional MinerServiceGatewayClient instance. 
                            If not provided, a new one will be instantiated.
            service_api_endpoint: The API endpoint of this miner_service itself,
                                  passed to the gateway_client for registration (if a new client is created).
        """
        self.client = gateway_client if gateway_client else MinerServiceGatewayClient(service_api_endpoint=service_api_endpoint)
        # Ensure the client is registered, or will attempt to register on first call.
        # For a query module, it's crucial the service is registered before use.
        self._owns_client = gateway_client is None  # Track if we created our own client
        logger.info("Query module initialized with MinerServiceGatewayClient.")
        
        # For debugging and monitoring
        self._api_call_count = 0
        self._cache_hit_count = 0
        
    async def cleanup(self):
        """Cleanup resources when the module is done being used"""
        # Only close the session if we created our own client
        if self._owns_client and self.client and hasattr(self.client, 'session') and self.client.session and not self.client.session.closed:
            try:
                await self.client.session.close()
                logger.debug("Closed client session in QueryModule cleanup")
            except Exception as e:
                logger.error(f"Error closing client session in QueryModule cleanup: {e}")
        
        # Also explicitly clean up any associated resources that might hold references to sessions
        # This helps the garbage collector release resources more effectively
        if hasattr(self, 'client'):
            self.client = None
    
    def reset_stats(self):
        """Reset performance tracking stats."""
        self._api_call_count = 0
        self._cache_hit_count = 0

    def get_stats(self) -> Dict[str, int]:
        """Get performance tracking stats."""
        return {
            "api_calls": self._api_call_count,
            "cache_hits": self._cache_hit_count
        }
    
    def _load_confined_miners(self) -> List[Dict[str, Any]]:
        """
        Load confined miners from services/confined/res.json
        
        Returns:
            List of miner dictionaries from the confined file
        """
        try:
            # Construct the path to the confined miners file
            confined_file_path = os.path.join(os.path.dirname(__file__), "..", "..", "confined", "res.json")
            
            # Check if the file exists
            if not os.path.exists(confined_file_path):
                logger.warning(f"Confined miners file not found at {confined_file_path}")
                return []
            
            # Load the JSON data
            with open(confined_file_path, 'r') as f:
                confined_data = json.load(f)
            
            # Extract miners from the data structure
            if isinstance(confined_data, dict) and "data" in confined_data:
                miners_data = confined_data["data"]
                if isinstance(miners_data, dict) and "miners" in miners_data:
                    miners = miners_data["miners"]
                    if isinstance(miners, list):
                        logger.info(f"Successfully loaded {len(miners)} confined miners")
                        return miners
            
            logger.warning(f"Invalid confined miners file structure: {confined_data}")
            return []
            
        except Exception as e:
            logger.error(f"Error loading confined miners: {str(e)}", exc_info=True)
            return []
    
    async def _safe_get_compute_resource(self, resource_id: str, context: str = "") -> Optional[Dict[str, Any]]:
        """
        Safely fetch a compute resource, handling 404 errors gracefully.
        
        Args:
            resource_id: The ID of the compute resource to fetch
            context: Additional context for logging (e.g., miner_id)
        
        Returns:
            Compute resource data or None if not found or error occurred
        """
        try:
            return await self.client.get_compute_resource(resource_id)
        except aiohttp.ClientResponseError as e:
            if e.status == 404:
                logger.warning(f"Compute resource {resource_id} not found{context and f' ({context})' or ''}")
                return None
            else:
                logger.error(f"Error fetching compute resource {resource_id}{context and f' ({context})' or ''}: {e}")
                return None
        except Exception as e:
            logger.error(f"Unexpected error fetching compute resource {resource_id}{context and f' ({context})' or ''}: {e}")
            return None
    
    async def get_miner_details(self, miner_id: str) -> Dict[str, Any]:
        """
        Get comprehensive details about a specific miner including compute resources 
        and Bittensor data, via the Interface Gateway.
        
        Args:
            miner_id: ID of the miner to retrieve
            
        Returns:
            Dictionary containing miner details, or an error message.
        """
        try:
            logger.info(f"Fetching details for miner {miner_id} via gateway.")
            miner_data = await self.client.get_miner(miner_id)
            
            if not miner_data:
                # Check if it's a confined miner
                confined_miners = self._load_confined_miners()
                for confined_miner in confined_miners:
                    if confined_miner.get("id") == miner_id:
                        miner_data = confined_miner
                        logger.info(f"Found miner {miner_id} in confined miners")
                        break
                
                if not miner_data:
                    logger.warning(f"Miner with ID {miner_id} not found via gateway or in confined miners.")
                    return {"success": False, "message": f"Miner {miner_id} not found"}
            
            # Fetch compute resources if their IDs are present
            compute_resource_details = []
            missing_resources = []
            if "compute_resources" in miner_data and isinstance(miner_data["compute_resources"], list):
                for resource_id in miner_data["compute_resources"]:
                    if isinstance(resource_id, str):
                        # Skip invalid resource IDs like "cpu" - add validation check
                        # Assuming valid IDs should be UUIDs or alphanumeric with reasonable length
                        if resource_id.lower() in ["cpu", "gpu", "ram", "storage", "network"]:
                            logger.warning(f"Skipping invalid compute resource type ID: {resource_id}")
                            continue
                        
                        cr_detail = await self._safe_get_compute_resource(resource_id, f"miner {miner_id}")
                        if cr_detail:
                            compute_resource_details.append(cr_detail)
                        else:
                            missing_resources.append(resource_id)
                    else:
                        logger.warning(f"Encountered non-string resource_id {resource_id} for miner {miner_id}")
            
            miner_data["compute_resources_details"] = compute_resource_details
            if missing_resources:
                miner_data["missing_compute_resources"] = missing_resources
            
            query_params_bt = {"filter_query": json.dumps({"miner_id": miner_id, "_limit": 1})} 
            bittensor_registrations = await self.client._request("GET", "bittensor_miners", params=query_params_bt)
            
            bittensor_data = None
            if isinstance(bittensor_registrations, list) and bittensor_registrations:
                bittensor_data = bittensor_registrations[0]
                logger.debug(f"Found Bittensor registration for miner {miner_id}.")
            else:
                logger.debug(f"No Bittensor registration found for miner {miner_id}. Response: {bittensor_registrations}")

            return {
                "success": True,
                "miner": miner_data, 
                "has_bittensor_registration": bittensor_data is not None,
                "bittensor_registration": bittensor_data
            }
            
        except Exception as e:
            logger.error(f"Error retrieving miner details for {miner_id} via gateway: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error retrieving miner details: {str(e)}"}
    
    async def get_encrypted_miner_details(self, miner_id: str, encryption_key: Optional[str] = None, service_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get comprehensive details about a specific miner with encryption support.
        This method fetches the miner, compute resources, and Bittensor data,
        and can optionally encrypt the response for secure transmission.
        
        Args:
            miner_id: ID of the miner to retrieve
            encryption_key: Optional encryption key to use for response encryption
            service_name: Optional service name for logging/context
            
        Returns:
            Dictionary containing miner details, or an error message.
            If encryption_key is provided, the result will be encrypted before returning.
        """
        try:
            logger.info(f"Fetching encrypted details for miner {miner_id}" + (f" for service {service_name}" if service_name else ""))
            
            # Get the base miner data using the standard method
            # This will automatically check both gateway and confined miners
            result = await self.get_miner_details(miner_id)
            
            # If encryption key is provided and result was successful, encrypt it
            if encryption_key and result.get("success", False):
                try:
                    # Import encryption utilities
                    from src.middleware.encryption import encrypt_payload

                    # Encrypt the response
                    encrypted_result = encrypt_payload(result, encryption_key, service_name)
                    logger.debug(f"Successfully encrypted miner details response for {miner_id}")
                    
                    # Return the encrypted string with metadata
                    return {
                        "_encrypted": True,
                        "_encryption_service": service_name,
                        "payload": encrypted_result
                    }
                except Exception as e:
                    logger.error(f"Error encrypting miner details response: {str(e)}")
                    # Fall back to unencrypted response with error message
                    result["encryption_error"] = str(e)
            
            return result
            
        except Exception as e:
            logger.error(f"Error retrieving encrypted miner details for {miner_id}: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error retrieving encrypted miner details: {str(e)}"}
    
    async def list_miners(self, 
                          include_resources: bool = True, 
                          include_bittensor: bool = True, 
                          gateway_params: Optional[Dict[str, Any]] = None,
                          exclude_coldkey: Optional[str] = None
                         ) -> Dict[str, Any]:
        """
        List all miners via the Interface Gateway with optional resource and Bittensor data.
        Also includes confined miners from services/confined/res.json.
        
        Args:
            include_resources: Whether to fetch detailed compute resource information.
            include_bittensor: Whether to fetch Bittensor registration data.
            gateway_params: Optional parameters to pass to the gateway (e.g., pagination).
            exclude_coldkey: Optional coldkey to exclude from results (filters out miners with this coldkey).
                           If None, defaults to excluding ['5FCWi3ZoP5Z8tgj2MkwCe4K2E3Z9hAuqHKbVEnpoAFfHRhDC', 
                           '5HH2dkbSAeai1QgHcvcFXnfR2DDKgU7npDmMfkuDrnzwSSra', '5GYsGZe8Ckmjo4RcHCGVyQSdvnDMPLBH29JPMzMv1eJQSE3u',
                           '5EUxKmkd1LDtbP1FvRPb8V3wg4WvoSZrRoTE7pmaAV7L9Noa', '5GYWAtYxo25jhZom7LWmEKpQKNs1cL9MX7XZ5d3ZiBRAezA4',
                           '5EWhLMVSfrW8Zdzsr6wm4GXV4gKb6ksLaQ9H96xLRfjpZwzW', '5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh', 
                           '5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7'].
            
        Returns:
            Dictionary with a list of miners, optionally with detailed compute resource data and Bittensor data.
        """
        try:
            # Reset performance tracking for this operation
            self.reset_stats()
            
            # Default coldkeys to exclude if none specified
            DEFAULT_EXCLUDED_COLDKEYS = [
                "5FCWi3ZoP5Z8tgj2MkwCe4K2E3Z9hAuqHKbVEnpoAFfHRhDC",
                "5HH2dkbSAeai1QgHcvcFXnfR2DDKgU7npDmMfkuDrnzwSSra",
                "5GYsGZe8Ckmjo4RcHCGVyQSdvnDMPLBH29JPMzMv1eJQSE3u",
                "5CATacb2QQaJWpDxBRdmyitupUs3YpLNupG2iKXVTsY18ycc",
                "5Ci9oQvDaXojB9rHYZoS4vKpPtDs3Y1dtL9RQ2jW11uA8E91",
                "5HnGVPaMsKNh5LpqxX7aQjDpKkhLFH9iaYVqZEDwuF8nMXER",
                "5H5ySu9qmG61UbDrtGVrYHkEUSLoegk6wVN7uQsCNRHqBFpe",
                "5H5ySu9qmG61UbDrtGVrYHkEUSLoegk6wVN7uQsCNRHqBFpe",
                "5GWuWV6ghS6C59mnzCjbzvDfSBqL7FgDqFyvgZ7jTof6Ryzv",
                "5DPhKQ8sLgyNi94upnTJ6MFZGkBob9PwgMxueb5eMe4kYzr9",
                "5HnGVPaMsKNh5LpqxX7aQjDpKkhLFH9iaYVqZEDwuF8nMXER",
                "5GhDCqtR8TcSZPHgTeRrujkVJFTp3bCJzWaewrFKrA3wqov",
                "5H5pWYr98eNtnrf4NAWx9DqDArFrG6MFLEpAF7VroTkhYX",
                "5Evk6SXTVTa5oaTmArrUmu2T69RWDcXwPaVW1N2b1xPpJSW",
                "5EUjmYECrYHP0HWAVaB2UpAvydh8LpHQP3VBWj3sU0NNZSWW",
                "5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7",
                "5CVWowMjxiL4gdprEWK7DkQUJ18YChVE1fwbNg5t9BBEUMHR",
                "5GHaXpxyi2TTi3vdXkv9k6q3QQCVyLiZMQi7SxAbUSjBxvWj",
"5FAKiN8vMgZzvaxLJb8cQHLah5ikiR8GqeeKKGcQCHUwrscu",
"5Dvp2s6a6ZovEhojzcZyffZ6xPxT2wih5TMHAupVZnbMczPD",
"5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh",
"5GTFmsmgcaBfAQ5fs4hNWMGFGZBrE9umhXHV5LGf4uEUd3MZ",
"5EUjmYECrYHPoHWAVaB1UpAvydh8LpHQP3VbWJ3sU0NNZSWW",
"5CPHmYsmwosVmpbr4bUvQayfDNLjmfmnwSGScoprFfViyCHx",
"5HdFk56nBjJdBjyjddRCvqecMChRNcnX9hy1TnHNo5kJnHM4",
"5CewemHCFC1XoAU58RZgYUe3uLssNxwZUJokz2H89wEN9fqK",
"5HdFk56nBjJdBjyjddRCvqecMChRNcnX9hy1TnHNo5kJnHM4",
"5GgPYyZvUX3U57zmrFa9uUZLY4qrxbpHAAhURnMoLXtnSiis",
"5EUjmYECrYHPuHWAVaB1UpAvydh8LpHQP3VbWJsUoNNZSWW",
"5H97bDtiUih9AN87GcRxpougC7GgMvfHAdGDytRMVJqPPQFg",
"5DJPnGh95RErucUKoNgynpCue6y39sWK182D6PFrqfDVsC41",
"5EpzMa1vL3P1PL2kME6i6YWg5keXGBsz2ZQSqu5GEWWMytgd",
"5GgPYyZvUX3U57zmrFa9uUZLY4qrxbpHAAhURnMoLXtnSiis",
                # "5Dvp2s6a6ZovEhojzcZyffZ6xPxT2wih5TMHAupVZnbMczPD",
                "5DFyFRJWGzSEyDzed8JzM8hTDHLMWmGqaKEWxCeftaeheEz8",
                "5CD7gmvf4bVtDc84drsoT6Jy3WGCPKYj67DexxYAYbXsmeCi",
                "5EUxKmkd1LDtbP1FvRPb8V3wg4WvoSZrRoTE7pmaAV7L9Noa",
                "5GYWAtYxo25jhZom7LWmEKpQKNs1cL9MX7XZ5d3ZiBRAezA4",
                "5EWhLMVSfrW8Zdzsr6wm4GXV4gKb6ksLaQ9H96xLRfjpZwzW",
                # "5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh",
                "5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7",
                "5FdwWTDqJ3upq3VK8Ss1B2nwKyCr5EYKVQkYfdAgD",
                "5GWuWV6ghS6C59mnzCjbzvDfSBqL7FgDqFyvgZ7jTof6Ryzv",
                "5DsuW43uKvNgeuEiZkkf8hyW6AWi7g5CKpT1jGfQ4HwMxw4t"
            ]
            
            # If exclude_coldkey is provided, use it as a single exclusion
            # Otherwise, use the default list of excluded coldkeys
            if exclude_coldkey is not None:
                effective_exclude_coldkeys = [exclude_coldkey]
            else:
                effective_exclude_coldkeys = DEFAULT_EXCLUDED_COLDKEYS
            
            logger.info(f"Listing miners via gateway. Resources: {include_resources}, BT: {include_bittensor}, Exclude coldkeys: {effective_exclude_coldkeys}")
            all_miners_data = await self.client._request("GET", "miners", params=gateway_params)

            if not isinstance(all_miners_data, list):
                logger.error(f"Failed to list miners or received unexpected response: {all_miners_data}")
                return {"success": False, "message": "Failed to retrieve miners"}
            
            if not all_miners_data:
                logger.info("No miners found.")
                return {"success": True, "miners": [], "count": 0}

            processed_miners = []
            bittensor_data_by_miner_id = {}
            total_missing_resources = []
            excluded_miners_count = 0

            # If we're including Bittensor data, pre-fetch all Bittensor registrations 
            # to reduce individual API calls
            if include_bittensor and all_miners_data:
                try:
                    logger.info("Attempting bulk Bittensor prefetch...")
                    # Add timeout for bulk fetch
                    bulk_fetch_timeout = 10  # 10 second timeout for bulk fetch
                    
                    all_bt_registrations = await asyncio.wait_for(
                        self.client._request("GET", "bittensor_miners"),
                        timeout=bulk_fetch_timeout
                    )
                    
                    if isinstance(all_bt_registrations, list) and all_bt_registrations:
                        # Index them by miner_id for quick lookup
                        for reg in all_bt_registrations:
                            if isinstance(reg, dict) and "miner_id" in reg:
                                miner_id = reg["miner_id"]
                                bittensor_data_by_miner_id[miner_id] = reg
                        logger.info(f"Successfully bulk pre-fetched {len(bittensor_data_by_miner_id)} Bittensor registrations")
                    else:
                        logger.warning(f"Bulk Bittensor fetch returned unexpected format: {type(all_bt_registrations)}, length: {len(all_bt_registrations) if isinstance(all_bt_registrations, list) else 'N/A'}")
                        
                except asyncio.TimeoutError:
                    logger.warning(f"Bulk Bittensor fetch timed out after {bulk_fetch_timeout}s. Will use parallel fetching.")
                except Exception as e:
                    logger.warning(f"Error pre-fetching Bittensor registrations: {e}. Will fetch individually if needed.")

            # OPTIMIZATION: Pre-fetch all compute resources in bulk
            all_compute_resources = {}
            if include_resources:
                try:
                    # Get all unique compute resource IDs from all miners
                    all_resource_ids = set()
                    for miner_data in all_miners_data:
                        if isinstance(miner_data, dict) and "compute_resources" in miner_data:
                            if isinstance(miner_data["compute_resources"], list):
                                for resource_id in miner_data["compute_resources"]:
                                    if isinstance(resource_id, str) and resource_id.strip():
                                        # Skip invalid resource IDs like "cpu"
                                        if resource_id.lower() not in ["cpu", "gpu", "ram", "storage", "network"]:
                                            all_resource_ids.add(resource_id.strip())
                    
                    logger.info(f"Pre-fetching {len(all_resource_ids)} unique compute resources")
                    
                    # Fetch all compute resources in one bulk call
                    if all_resource_ids:
                        all_resources_data = await self.client._request("GET", "compute_resources")
                        
                        if isinstance(all_resources_data, list):
                            # Index them by ID for quick lookup
                            for resource in all_resources_data:
                                if isinstance(resource, dict) and "id" in resource:
                                    all_compute_resources[resource["id"]] = resource
                            logger.info(f"Successfully pre-fetched {len(all_compute_resources)} compute resources")
                        else:
                            logger.warning(f"Unexpected compute resources response format: {type(all_resources_data)}")
                            
                except Exception as e:
                    logger.warning(f"Error pre-fetching compute resources: {e}. Will fetch individually if needed.")

            # Collect miners that need individual Bittensor fetching for parallel processing
            miners_needing_bittensor = []
            missing_resource_ids_for_parallel = set()
            
            # First pass: identify what data is missing and needs parallel fetching
            for miner_data in all_miners_data:
                if not isinstance(miner_data, dict) or "id" not in miner_data:
                    logger.warning(f"Skipping invalid miner data item: {miner_data}")
                    continue
                
                current_miner_id = miner_data["id"]
                
                # Check if we need Bittensor data for this miner
                if (include_bittensor or effective_exclude_coldkeys) and current_miner_id not in bittensor_data_by_miner_id:
                    miners_needing_bittensor.append(current_miner_id)
                
                # Check for missing compute resources
                if include_resources and "compute_resources" in miner_data and isinstance(miner_data["compute_resources"], list):
                    for resource_id in miner_data["compute_resources"]:
                        if isinstance(resource_id, str) and resource_id.strip():
                            resource_id = resource_id.strip()
                            if (resource_id.lower() not in ["cpu", "gpu", "ram", "storage", "network"] and 
                                resource_id not in all_compute_resources):
                                missing_resource_ids_for_parallel.add(resource_id)
            
            # Skip individual Bittensor fetching to prevent slowdowns
            additional_bittensor_data = {}
            if miners_needing_bittensor:
                logger.warning(f"Skipping individual Bittensor fetches for {len(miners_needing_bittensor)} miners to ensure fast response. Use bulk Bittensor prefetch instead.")
            
            # Parallel fetch missing compute resources
            additional_compute_resources = {}
            if missing_resource_ids_for_parallel:
                logger.info(f"Parallel fetching {len(missing_resource_ids_for_parallel)} missing compute resources")
                additional_compute_resources = await self._parallel_fetch_compute_resources(list(missing_resource_ids_for_parallel))
                # Merge with existing data
                all_compute_resources.update(additional_compute_resources)

            # Second pass: process all miners with complete data
            for miner_data in all_miners_data:
                if not isinstance(miner_data, dict) or "id" not in miner_data:
                    continue
                
                current_miner_id = miner_data["id"]

                # Check if we need to exclude this miner based on coldkey
                # Only apply exclusion if we have Bittensor data available
                if effective_exclude_coldkeys and bittensor_data_by_miner_id:
                    bt_reg_data = bittensor_data_by_miner_id.get(current_miner_id)
                    
                    # Check if this miner has any of the excluded coldkeys
                    if bt_reg_data and isinstance(bt_reg_data, dict):
                        miner_coldkey = bt_reg_data.get("coldkey")
                        if not miner_coldkey:
                            # Also check in network_info
                            network_info = bt_reg_data.get("network_info", {})
                            miner_coldkey = network_info.get("coldkey")
                        
                        if miner_coldkey and miner_coldkey in effective_exclude_coldkeys:
                            logger.debug(f"Excluding miner {current_miner_id} due to coldkey filter: {miner_coldkey}")
                            excluded_miners_count += 1
                            continue  # Skip this miner
                elif effective_exclude_coldkeys and not bittensor_data_by_miner_id:
                    # If we have no Bittensor data at all, log a warning but continue without exclusion
                    if current_miner_id == all_miners_data[0].get("id"):  # Log only once
                        logger.warning(f"Coldkey exclusion requested but no Bittensor data available. Proceeding without exclusion filtering.")

                if include_resources:
                    compute_resource_details = []
                    missing_resources = []
                    if "compute_resources" in miner_data and isinstance(miner_data["compute_resources"], list):
                        for resource_id in miner_data["compute_resources"]:
                            if isinstance(resource_id, str) and resource_id.strip():
                                # Skip invalid resource IDs like "cpu"
                                if resource_id.lower() in ["cpu", "gpu", "ram", "storage", "network"]:
                                    logger.warning(f"Skipping invalid compute resource type ID: {resource_id}")
                                    continue
                                
                                # Use pre-fetched data (now includes parallel-fetched data)
                                resource_id = resource_id.strip()
                                if resource_id in all_compute_resources:
                                    compute_resource_details.append(all_compute_resources[resource_id])
                                    self._cache_hit_count += 1
                                else:
                                    missing_resources.append(resource_id)
                    
                    miner_data["compute_resources_details"] = compute_resource_details
                    if missing_resources:
                        miner_data["missing_compute_resources"] = missing_resources
                        total_missing_resources.extend(missing_resources)
                
                if include_bittensor:
                    # Use pre-fetched data (now includes parallel-fetched data)
                    bt_reg_data = bittensor_data_by_miner_id.get(current_miner_id)
                    if bt_reg_data:
                        self._cache_hit_count += 1
                    
                    miner_data['has_bittensor_registration'] = bt_reg_data is not None
                    miner_data['bittensor_registration'] = bt_reg_data
                
                processed_miners.append(miner_data)
            
            result = {
                "success": True,
                "miners": processed_miners,
                "count": len(processed_miners)
            }
            
            # Add information about excluded miners if any
            if effective_exclude_coldkeys and excluded_miners_count > 0:
                result["excluded_miners_count"] = excluded_miners_count
                result["excluded_coldkeys"] = effective_exclude_coldkeys
                logger.info(f"Excluded {excluded_miners_count} miners with coldkeys: {effective_exclude_coldkeys}")
            
            # Add summary of missing resources if any
            if total_missing_resources:
                result["missing_resources_summary"] = {
                    "total_missing": len(total_missing_resources),
                    "missing_resource_ids": list(set(total_missing_resources))  # Remove duplicates
                }
                logger.warning(f"Found {len(total_missing_resources)} missing compute resources across all miners")
            
            # Add performance metrics to the result
            performance_stats = self.get_stats()
            optimizations_used = []
            if include_resources:
                optimizations_used.append("bulk_compute_resource_prefetch")
            if include_bittensor:
                optimizations_used.append("bulk_bittensor_prefetch")
            if miners_needing_bittensor or missing_resource_ids_for_parallel:
                optimizations_used.append("parallel_missing_data_fetch")
            
            result["performance_stats"] = {
                "total_api_calls": performance_stats["api_calls"],
                "cache_hits": performance_stats["cache_hits"],
                "miners_processed": len(processed_miners),
                "optimizations_used": optimizations_used,
                "parallel_bittensor_fetches": len(miners_needing_bittensor),
                "parallel_resource_fetches": len(missing_resource_ids_for_parallel)
            }
            
            # Load and merge confined miners
            confined_miners = self._load_confined_miners()
            if confined_miners:
                # Filter confined miners based on exclude_coldkey if specified
                filtered_confined_miners = []
                additional_excluded_count = 0
                
                for confined_miner in confined_miners:
                    # Check if we need to exclude this confined miner based on coldkey
                    if effective_exclude_coldkeys:
                        # Check if confined miner has bittensor registration data
                        bt_reg_data = confined_miner.get("bittensor_registration")
                        if bt_reg_data and isinstance(bt_reg_data, dict):
                            miner_coldkey = bt_reg_data.get("coldkey")
                            if not miner_coldkey:
                                # Also check in network_info
                                network_info = bt_reg_data.get("network_info", {})
                                miner_coldkey = network_info.get("coldkey")
                            
                            if miner_coldkey and miner_coldkey in effective_exclude_coldkeys:
                                logger.debug(f"Excluding confined miner {confined_miner.get('id')} due to coldkey filter: {miner_coldkey}")
                                additional_excluded_count += 1
                                continue  # Skip this confined miner
                    
                    # Ensure the confined miner has the required fields based on include flags
                    if not include_resources:
                        # Remove compute resource details if not requested
                        if "compute_resources_details" in confined_miner:
                            del confined_miner["compute_resources_details"]
                    
                    if not include_bittensor:
                        # Remove bittensor data if not requested
                        if "bittensor_registration" in confined_miner:
                            del confined_miner["bittensor_registration"]
                        if "has_bittensor_registration" in confined_miner:
                            del confined_miner["has_bittensor_registration"]
                    else:
                        # Ensure has_bittensor_registration field is set
                        if "has_bittensor_registration" not in confined_miner:
                            confined_miner["has_bittensor_registration"] = "bittensor_registration" in confined_miner and confined_miner["bittensor_registration"] is not None
                    
                    filtered_confined_miners.append(confined_miner)
                
                # Merge confined miners with processed miners
                result["miners"].extend(filtered_confined_miners)
                result["count"] = len(result["miners"])
                
                # Update excluded count if additional confined miners were excluded
                if additional_excluded_count > 0:
                    result["excluded_miners_count"] = result.get("excluded_miners_count", 0) + additional_excluded_count
                
                logger.info(f"Added {len(filtered_confined_miners)} confined miners to result (excluded {additional_excluded_count} confined miners)")
            
            logger.info(f"Successfully processed {len(processed_miners)} gateway miners + {len(confined_miners)} confined miners with optimizations. "
                       f"API calls: {performance_stats['api_calls']}, Cache hits: {performance_stats['cache_hits']}")
            return result
            
        except Exception as e:
            logger.error(f"Error listing miners via gateway: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error listing miners: {str(e)}", "miners": [], "count": 0}

    async def get_miner_compute_resources(self, miner_id: str) -> Dict[str, Any]:
        """
        Get detailed compute resources for a specific miner via the Interface Gateway.
        
        Args:
            miner_id: ID of the miner to retrieve compute resources for.
            
        Returns:
            Dictionary containing compute resources data, or an error message.
        """
        try:
            logger.info(f"Fetching compute resources for miner {miner_id} via gateway.")
            miner_data = await self.client.get_miner(miner_id)

            if not miner_data:
                # Check if it's a confined miner
                confined_miners = self._load_confined_miners()
                for confined_miner in confined_miners:
                    if confined_miner.get("id") == miner_id:
                        miner_data = confined_miner
                        logger.info(f"Found miner {miner_id} in confined miners for compute resources")
                        break
                
                if not miner_data:
                    logger.warning(f"Miner with ID {miner_id} not found when fetching its compute resources.")
                    return {"success": False, "message": f"Miner with ID {miner_id} not found"}
            
            resource_ids = miner_data.get('compute_resources', [])
            if not isinstance(resource_ids, list):
                logger.warning(f"Miner {miner_id} has invalid 'compute_resources' field: {resource_ids}")
                return {"success": True, "miner_id": miner_id, "compute_resources": [], "count": 0}

            compute_resources_details = []
            missing_resources = []
            for resource_id in resource_ids:
                if isinstance(resource_id, str):
                    # Skip invalid resource IDs like "cpu" - add validation check
                    # Assuming valid IDs should be UUIDs or alphanumeric with reasonable length
                    if resource_id.lower() in ["cpu", "gpu", "ram", "storage", "network"]:
                        logger.warning(f"Skipping invalid compute resource type ID: {resource_id}")
                        continue
                    
                    cr_detail = await self._safe_get_compute_resource(resource_id, f"miner {miner_id}")
                    if cr_detail:
                        compute_resources_details.append(cr_detail)
                    else:
                        missing_resources.append(resource_id)
            
            # If we found any resources, return success with the ones we found
            return {
                "success": True,
                "miner_id": miner_id,
                "compute_resources": compute_resources_details,
                "count": len(compute_resources_details),
                "missing_resources": missing_resources
            }
            
        except Exception as e:
            logger.error(f"Error retrieving compute resources for miner {miner_id}: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error retrieving compute resources: {str(e)}"}

    async def list_miners_with_bittensor(self, 
                                         include_resources: bool = True,
                                         gateway_params_bt: Optional[Dict[str, Any]] = None,
                                         gateway_params_miners: Optional[Dict[str, Any]] = None,
                                         exclude_coldkey: Optional[str] = None
                                        ) -> Dict[str, Any]:
        """
        List all miners that have Bittensor registrations, via the Interface Gateway.
        Optionally includes compute resources for each miner.

        Args:
            include_resources: Whether to fetch and embed compute resource details.
            gateway_params_bt: Optional params for fetching bittensor_miners (e.g., pagination).
            gateway_params_miners: Optional params for fetching individual miners if needed (rarely used here).
            exclude_coldkey: Optional coldkey to exclude from results (filters out miners with this coldkey).
                           If None, defaults to excluding ['5FCWi3ZoP5Z8tgj2MkwCe4K2E3Z9hAuqHKbVEnpoAFfHRhDC', 
                           '5HH2dkbSAeai1QgHcvcFXnfR2DDKgU7npDmMfkuDrnzwSSra', '5GYsGZe8Ckmjo4RcHCGVyQSdvnDMPLBH29JPMzMv1eJQSE3u',
                           '5EUxKmkd1LDtbP1FvRPb8V3wg4WvoSZrRoTE7pmaAV7L9Noa', '5GYWAtYxo25jhZom7LWmEKpQKNs1cL9MX7XZ5d3ZiBRAezA4',
                           '5EWhLMVSfrW8Zdzsr6wm4GXV4gKb6ksLaQ9H96xLRfjpZwzW', '5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh', 
                           '5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7'].

        Returns:
            Dictionary with a list of miners, their Bittensor data, and optionally compute resources.
        """
        try:
            # Default coldkeys to exclude if none specified
            DEFAULT_EXCLUDED_COLDKEYS = [
                "5FCWi3ZoP5Z8tgj2MkwCe4K2E3Z9hAuqHKbVEnpoAFfHRhDC",
                "5HH2dkbSAeai1QgHcvcFXnfR2DDKgU7npDmMfkuDrnzwSSra",
                "5GYsGZe8Ckmjo4RcHCGVyQSdvnDMPLBH29JPMzMv1eJQSE3u",
                "5CATacb2QQaJWpDxBRdmyitupUs3YpLNupG2iKXVTsY18ycc",
                "5Ci9oQvDaXojB9rHYZoS4vKpPtDs3Y1dtL9RQ2jW11uA8E91",
                "5HnGVPaMsKNh5LpqxX7aQjDpKkhLFH9iaYVqZEDwuF8nMXER",
                "5H5ySu9qmG61UbDrtGVrYHkEUSLoegk6wVN7uQsCNRHqBFpe",
                "5H5ySu9qmG61UbDrtGVrYHkEUSLoegk6wVN7uQsCNRHqBFpe",
                "5DPhKQ8sLgyNi94upnTJ6MFZGkBob9PwgMxueb5eMe4kYzr9",
                "5GWuWV6ghS6C59mnzCjbzvDfSBqL7FgDqFyvgZ7jTof6Ryzv",
                "5HnGVPaMsKNh5LpqxX7aQjDpKkhLFH9iaYVqZEDwuF8nMXER",
                "5GhDCqtR8TcSZPHgTRrUjkVJFTp3bCJUzWaewrFKrA3wqov",
                "5H5pWYr98eNtnrf4NAWX9DqDArFrG6MFLEpAF7VroTkhYX",
                "5Evk6SXTVTa50aTmArrUmu2T69RWDcXwPaVW1N2b1xPpJSW",
                "5EUjmYECrYHPoHWAVaB2UpAvydh8LHQP3VbWJ3sU0NNZSWW",
                "5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7",
                "5EpzMa1vL3P1PL2kME6i6YWg5keXGBsz2ZQSqu5GEWWMytgd",
                "5CVWowMjxiL4gdprEWK7DkQUJ18YChVE1fwbNg5t9BBEUMHR",
                "5GHaXpxyi2TTi3vdXkv9k6q3QQCVyLiZMQi7SxAbUSjBxvWj",
"5FAKiN8vMgZzvaxLJb8cQHLah5ikiR8GqeeKKGcQCHUwrscu",
"5Dvp2s6a6ZovEhojzcZyffZ6xPxT2wih5TMHAupVZnbMczPD",
"5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh",
"5GTFmsmgcaBfAQ5fs4hNWMGFGZBrE9umhXHV5LGf4uEUd3MZ",
"5CewemHCFC1XoAU58RZgYUe3uLssNxwZUJokz2H89wEN9fqK",
"5EUjmYECrYHPoHWAViB2UpAvydh8LpHQP3VbWj3sU0NNZSWW",
"5CPHmYsmwusVmpbr4bUvQayfDNLjmfmnwSGScuprFfViyCHx",
"5HdFk56nBjJdBjyjddRCvqecMChRNcnX9hy1TnHNo5kJnHM4",
"5HdFk56nBjJdBjyjddRCvqecMChRNcnX9hy1TnHNo5kJnHM4",
"5EUjmYECrYHPuHWAVoB2UpAvydh8LpHQP3VbWj3sUoNNZSWW",
"5GgPYyZvUX3U57zmrFa9uUZLY4qrxbpHAAhURnMoLXtnSiis",
"5H97bDtiUih9AN87GcRxpougC7GgMvfHAdGDytRMVJqPPQFg",
"5DJPnGh95RErucUKoNgynpCue6y39sWK182D6PFrqfDVsC41",
                # "5Dvp2s6a6ZovEhojzcZyffZ6xPxT2wih5TMHAupVZnbMczPD",
                "5DFyFRJWGzSEyDzed8JzM8hTDHLMWmGqaKEWxCeftaeheEz8",
                "5CD7gmvf4bVtDc84drsoT6Jy3WGCPKYj67DexxYAYbXsmeCi",
                "5EUxKmkd1LDtbP1FvRPb8V3wg4WvoSZrRoTE7pmaAV7L9Noa",
                "5GYWAtYxo25jhZom7LWmEKpQKNs1cL9MX7XZ5d3ZiBRAezA4",
                "5EWhLMVSfrW8Zdzsr6wm4GXV4gKb6ksLaQ9H96xLRfjpZwzW",
                # "5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh"
                # "5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh",
                "5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7",
                "5FdwWTDqJ3upq3VK8Ss1B2nwKyCr5EYKVQkYfdAgD",
                "5GWuWV6ghS6C59mnzCjbzvDfSBqL7FgDqFyvgZ7jTof6Ryzv",
                "5DsuW43uKvNgeuEiZkkf8hyW6AWi7g5CKpT1jGfQ4HwMxw4t"
            ]
            
            # If exclude_coldkey is provided, use it as a single exclusion
            # Otherwise, use the default list of excluded coldkeys
            if exclude_coldkey is not None:
                effective_exclude_coldkeys = [exclude_coldkey]
            else:
                effective_exclude_coldkeys = DEFAULT_EXCLUDED_COLDKEYS
            
            logger.info(f"Listing miners with Bittensor data. Resources: {include_resources}, BT Params: {gateway_params_bt}, Exclude coldkeys: {effective_exclude_coldkeys}")

            all_bittensor_regs = await self.client._request("GET", "bittensor_miners", params=gateway_params_bt)

            if not isinstance(all_bittensor_regs, list):
                logger.error(f"Failed to list bittensor_miners or received unexpected response: {all_bittensor_regs}")
                return {"success": False, "message": "Failed to retrieve Bittensor registrations"}
            
            if not all_bittensor_regs:
                logger.info("No Bittensor registrations found.")
                return {"success": True, "miners": [], "count": 0}

            miners_with_details = []
            total_missing_resources = []
            excluded_miners_count = 0
            
            for bt_reg_data in all_bittensor_regs:
                if not isinstance(bt_reg_data, dict) or "miner_id" not in bt_reg_data:
                    logger.warning(f"Skipping invalid Bittensor registration data: {bt_reg_data}")
                    continue
                
                # Check if we need to exclude this miner based on coldkey
                if effective_exclude_coldkeys:
                    miner_coldkey = bt_reg_data.get("coldkey")
                    if not miner_coldkey:
                        # Also check in network_info
                        network_info = bt_reg_data.get("network_info", {})
                        miner_coldkey = network_info.get("coldkey")
                    
                    if miner_coldkey and miner_coldkey in effective_exclude_coldkeys:
                        logger.info(f"Excluding miner {bt_reg_data['miner_id']} due to coldkey filter: {miner_coldkey}")
                        excluded_miners_count += 1
                        continue  # Skip this miner
                
                miner_id = bt_reg_data["miner_id"]
                miner_data = await self.client.get_miner(miner_id)
                if not miner_data:
                    logger.warning(f"Miner {miner_id} referenced by Bittensor registration {bt_reg_data.get('id', 'N/A')} not found.")
                    continue 
                
                if include_resources:
                    compute_resource_details = []
                    missing_resources = []
                    if "compute_resources" in miner_data and isinstance(miner_data["compute_resources"], list):
                        for resource_id in miner_data["compute_resources"]:
                            if isinstance(resource_id, str):
                                # Skip invalid resource IDs like "cpu" - add validation check
                                # Assuming valid IDs should be UUIDs or alphanumeric with reasonable length
                                if resource_id.lower() in ["cpu", "gpu", "ram", "storage", "network"]:
                                    logger.warning(f"Skipping invalid compute resource type ID: {resource_id}")
                                    continue
                                
                                cr_detail = await self._safe_get_compute_resource(resource_id, f"miner {miner_id}")
                                if cr_detail:
                                    compute_resource_details.append(cr_detail)
                                else:
                                    missing_resources.append(resource_id)
                    
                    miner_data["compute_resources_details"] = compute_resource_details
                    if missing_resources:
                        miner_data["missing_compute_resources"] = missing_resources
                        total_missing_resources.extend(missing_resources)
                
                miner_data["bittensor_registration"] = bt_reg_data 
                miner_data["has_bittensor_registration"] = True 
                miners_with_details.append(miner_data)
            
            logger.info(f"Successfully listed {len(miners_with_details)} miners with Bittensor data.")
            result = {
                "success": True,
                "miners": miners_with_details,
                "count": len(miners_with_details)
            }
            
            # Add information about excluded miners if any
            if effective_exclude_coldkeys and excluded_miners_count > 0:
                result["excluded_miners_count"] = excluded_miners_count
                result["excluded_coldkeys"] = effective_exclude_coldkeys
                logger.info(f"Excluded {excluded_miners_count} miners with coldkeys: {effective_exclude_coldkeys}")
            
            # Add summary of missing resources if any
            if total_missing_resources:
                result["missing_resources_summary"] = {
                    "total_missing": len(total_missing_resources),
                    "missing_resource_ids": list(set(total_missing_resources))  # Remove duplicates
                }
                logger.warning(f"Found {len(total_missing_resources)} missing compute resources in miners with Bittensor")
            
            # Load and merge confined miners that have Bittensor registration
            confined_miners = self._load_confined_miners()
            if confined_miners:
                # Filter confined miners to only include those with Bittensor registration
                confined_miners_with_bittensor = []
                additional_excluded_count = 0
                
                for confined_miner in confined_miners:
                    # Only include confined miners that have Bittensor registration
                    if not confined_miner.get("bittensor_registration"):
                        continue
                    
                    # Check if we need to exclude this confined miner based on coldkey
                    if effective_exclude_coldkeys:
                        bt_reg_data = confined_miner.get("bittensor_registration")
                        if bt_reg_data and isinstance(bt_reg_data, dict):
                            miner_coldkey = bt_reg_data.get("coldkey")
                            if not miner_coldkey:
                                # Also check in network_info
                                network_info = bt_reg_data.get("network_info", {})
                                miner_coldkey = network_info.get("coldkey")
                            
                            if miner_coldkey and miner_coldkey in effective_exclude_coldkeys:
                                logger.debug(f"Excluding confined miner {confined_miner.get('id')} due to coldkey filter: {miner_coldkey}")
                                additional_excluded_count += 1
                                continue  # Skip this confined miner
                    
                    # Ensure the confined miner has the required fields based on include flags
                    if not include_resources:
                        # Remove compute resource details if not requested
                        if "compute_resources_details" in confined_miner:
                            del confined_miner["compute_resources_details"]
                    
                    # Always include Bittensor data for this method
                    if "has_bittensor_registration" not in confined_miner:
                        confined_miner["has_bittensor_registration"] = True
                    
                    confined_miners_with_bittensor.append(confined_miner)
                
                # Merge confined miners with processed miners
                result["miners"].extend(confined_miners_with_bittensor)
                result["count"] = len(result["miners"])
                
                # Update excluded count if additional confined miners were excluded
                if additional_excluded_count > 0:
                    result["excluded_miners_count"] = result.get("excluded_miners_count", 0) + additional_excluded_count
                
                logger.info(f"Added {len(confined_miners_with_bittensor)} confined miners with Bittensor to result (excluded {additional_excluded_count} confined miners)")
            
            return result
            
        except Exception as e:
            logger.error(f"Error listing miners with Bittensor data: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error listing miners with Bittensor: {str(e)}"}

    async def search_miners_by_criteria(
        self, 
        location: Optional[str] = None,
        resource_type: Optional[str] = None, 
        has_bittensor: Optional[bool] = None,
        has_compute_resources: Optional[bool] = None,
        min_price: Optional[float] = None, 
        max_price: Optional[float] = None, 
        is_active: Optional[bool] = None, 
        include_resources: bool = True,
        include_bittensor: bool = True,
        gateway_list_miners_params: Optional[Dict[str, Any]] = None,
        exclude_coldkey: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Search for miners matching criteria, attempting server-side filtering first,
        then client-side for complex/nested conditions. Always includes compute resources
        and Bittensor data by default for complete information.

        Args:
            location: Filter by miner location (exact match, case-insensitive).
            resource_type: Filter if any compute resource matches type (exact match, case-insensitive).
            has_bittensor: Filter for miners with or without Bittensor registration.
            has_compute_resources: If True, only return miners with compute resources. If False, only return miners without compute resources. If None, return all miners.
            min_price: Filter if any compute resource has hourly_price >= min_price.
            max_price: Filter if any compute resource has hourly_price <= max_price.
            is_active: If True, filters for miners with status 'VERIFIED'. If False, filters for non-'VERIFIED'.
            include_resources: Whether to include compute resources details. True by default.
            include_bittensor: Whether to include Bittensor registration details. True by default.
            gateway_list_miners_params: Base parameters for the initial list_miners call (e.g., pagination).
            exclude_coldkey: Optional coldkey to exclude from results (filters out miners with this Bittensor coldkey).
                           If None, defaults to excluding ['5FCWi3ZoP5Z8tgj2MkwCe4K2E3Z9hAuqHKbVEnpoAFfHRhDC', 
                           '5HH2dkbSAeai1QgHcvcFXnfR2DDKgU7npDmMfkuDrnzwSSra', '5GYsGZe8Ckmjo4RcHCGVyQSdvnDMPLBH29JPMzMv1eJQSE3u',
                           '5EUxKmkd1LDtbP1FvRPb8V3wg4WvoSZrRoTE7pmaAV7L9Noa', '5GYWAtYxo25jhZom7LWmEKpQKNs1cL9MX7XZ5d3ZiBRAezA4',
                           '5EWhLMVSfrW8Zdzsr6wm4GXV4gKb6ksLaQ9H96xLRfjpZwzW', '5G43X58qN3azGAvepXnoxHh3ifm2KScdNRHz8d7ZWG9xaGqh', 
                           '5HKaFufGgUCvRDdxhVWvTeyxtbGJnYze3nsSThRj8NA42yi7'].

        Returns:
            Dictionary with a list of miners matching the criteria.
        """
        try:
            logger.info(f"Searching miners with criteria: Location={location}, ResourceType={resource_type}, Bittensor={has_bittensor}, HasCompute={has_compute_resources}, Price=({min_price}-{max_price}), Active={is_active}, ExcludeColdkey={exclude_coldkey}")

            miner_filters = {}
            if location:
                miner_filters["location"] = location 
            if is_active is not None:
                miner_filters["status"] = "VERIFIED" if is_active else {"op": "!=", "value": "VERIFIED"}
            
            current_gateway_params = gateway_list_miners_params.copy() if gateway_list_miners_params else {}
            if miner_filters:
                if "filter_query" in current_gateway_params:
                    try:
                        existing_filters = json.loads(current_gateway_params["filter_query"])
                        existing_filters.update(miner_filters)
                        current_gateway_params["filter_query"] = json.dumps(existing_filters)
                    except json.JSONDecodeError:
                        logger.warning("Could not merge existing filter_query with new criteria. Overwriting.")
                        current_gateway_params["filter_query"] = json.dumps(miner_filters)
                else:
                    current_gateway_params["filter_query"] = json.dumps(miner_filters)

            should_include_resources = include_resources or bool(resource_type or (min_price is not None) or (max_price is not None) or has_compute_resources is not None)
            should_include_bittensor = include_bittensor or has_bittensor is not None

            initial_result = await self.list_miners(
                include_resources=should_include_resources,
                include_bittensor=should_include_bittensor,
                gateway_params=current_gateway_params,
                exclude_coldkey=exclude_coldkey
            )

            if not initial_result["success"]:
                logger.error(f"Initial list_miners call failed during search: {initial_result['message']}")
                return initial_result
            
            candidate_miners = initial_result["miners"]
            if not candidate_miners:
                result = {"success": True, "miners": [], "count": 0}
                # Add exclusion information if coldkey filtering was applied
                if initial_result.get("excluded_miners_count", 0) > 0:
                    result["excluded_miners_count"] = initial_result.get("excluded_miners_count", 0)
                    result["excluded_coldkeys"] = initial_result.get("excluded_coldkeys", [])
                return result

            final_filtered_miners = []
            for miner in candidate_miners:
                if has_bittensor is not None:
                    miner_has_bittensor_reg = miner.get('has_bittensor_registration', False)
                    if has_bittensor != miner_has_bittensor_reg:
                        continue
                
                # Filter based on compute resources presence
                if has_compute_resources is not None:
                    # Check if miner has compute resources
                    compute_resources = miner.get("compute_resources", [])
                    compute_resources_details = miner.get("compute_resources_details", [])
                    
                    # A miner has compute resources if either the IDs list is non-empty or details are present
                    miner_has_resources = bool(compute_resources and len(compute_resources) > 0) or bool(compute_resources_details and len(compute_resources_details) > 0)
                    
                    if has_compute_resources != miner_has_resources:
                        logger.debug(f"Filtering out miner {miner.get('id')} - has_compute_resources={has_compute_resources}, miner_has_resources={miner_has_resources}")
                        continue
                
                passes_resource_filter = True
                if should_include_resources: 
                    if not miner.get("compute_resources_details"):
                        if resource_type or (min_price is not None) or (max_price is not None):
                            passes_resource_filter = False 
                    else:
                        resource_found_matching_criteria = False
                        for resource in miner["compute_resources_details"]:
                            type_match = True
                            if resource_type and resource.get('type', '').lower() != resource_type.lower():
                                type_match = False
                            
                            price_match = True
                            price = resource.get('hourly_price') 
                            if price is None and (min_price is not None or max_price is not None):
                                price_match = False 
                            elif min_price is not None and (price is None or price < min_price):
                                price_match = False
                            elif max_price is not None and (price is None or price > max_price):
                                price_match = False
                            
                            if type_match and price_match:
                                resource_found_matching_criteria = True
                                break 
                        
                        if (resource_type or (min_price is not None) or (max_price is not None)) and not resource_found_matching_criteria:
                            passes_resource_filter = False
                
                if not passes_resource_filter:
                    continue

                final_filtered_miners.append(miner)
            
            # Add count summary
            filtered_count = len(final_filtered_miners)
            total_count = len(candidate_miners)
            if has_compute_resources is not None:
                resources_filter_msg = f" (filtered for miners {'with' if has_compute_resources else 'without'} compute resources: {filtered_count}/{total_count})"
            else:
                resources_filter_msg = ""
            
            logger.info(f"Search completed. Found {filtered_count} miners matching all criteria{resources_filter_msg}.")
            result = {
                "success": True,
                "miners": final_filtered_miners,
                "count": filtered_count
            }
            
            # Add exclusion information if coldkey filtering was applied
            if initial_result.get("excluded_miners_count", 0) > 0:
                result["excluded_miners_count"] = initial_result.get("excluded_miners_count", 0)
                result["excluded_coldkeys"] = initial_result.get("excluded_coldkeys", [])
            
            # Include missing resources summary from initial result if present
            if "missing_resources_summary" in initial_result:
                result["missing_resources_summary"] = initial_result["missing_resources_summary"]
            
            return result
            
        except Exception as e:
            logger.error(f"Error searching miners by criteria: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error searching miners: {str(e)}"}

    async def get_miner_status_counts(self) -> Dict[str, Any]:
        """
        Get counts of miners by status (e.g., pending, verified, rejected) via the Interface Gateway.
        Ideally, the gateway would support aggregation or fetching only the 'status' field for efficiency.

        Returns:
            Dictionary with counts for each status, or an error message.
        """
        try:
            logger.info("Fetching miner status counts via gateway.")
            
            # Attempt to fetch only the status field if gateway supports it via params.
            # Example: params={"fields": "status"} or specific projection.
            # If not, list_miners will fetch default fields.
            # For this example, we assume list_miners fetches at least the 'status' field.
            # Pass minimal include flags to list_miners for efficiency.
            all_miners_result = await self.list_miners(
                include_resources=False, 
                include_bittensor=False, 
                gateway_params=None # Or params={ "fields": "status" } if supported
            )

            if not all_miners_result["success"]:
                logger.error(f"Failed to retrieve miners for status counts: {all_miners_result['message']}")
                return all_miners_result
            
            miners = all_miners_result["miners"]
            status_counts = {
                # Define expected statuses; adjust as per your Miner model's status values
                "pending_registration": 0,
                "VERIFIED": 0, # Assuming VERIFIED is an active/good status
                "active": 0, # If you use 'active' generically
                "inactive": 0,
                "rejected": 0,
                "unknown": 0
            }
            
            for miner in miners:
                status = miner.get('status', 'unknown').lower()
                # Normalize or map statuses if needed, e.g. if gateway returns various cases
                if status in status_counts:
                    status_counts[status] += 1
                else:
                    # If a new status appears that's not in the predefined keys
                    logger.warning(f"Encountered unexpected miner status: {miner.get('status')}")
                    status_counts["unknown"] += 1
            
            logger.info(f"Successfully calculated miner status counts: {status_counts}")
            return {
                "success": True,
                "counts": status_counts,
                "total": len(miners)
            }
            
        except Exception as e:
            logger.error(f"Error getting miner status counts: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error getting miner status counts: {str(e)}"}

    async def list_all_compute_resources(self, 
                                       resource_type: Optional[str] = None,
                                       location: Optional[str] = None,
                                       min_price: Optional[float] = None,
                                       max_price: Optional[float] = None,
                                       validation_status: Optional[str] = None,
                                       is_active: Optional[bool] = None,
                                       gateway_params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Get all compute resources via the Interface Gateway with optional filtering.
        
        Args:
            resource_type: Filter by resource type (e.g., 'cpu', 'gpu')
            location: Filter by location
            min_price: Filter by minimum hourly price
            max_price: Filter by maximum hourly price
            validation_status: Filter by validation status (e.g., 'verified', 'pending', 'failed')
            is_active: Filter by active status
            gateway_params: Additional gateway parameters (e.g., pagination)
            
        Returns:
            Dictionary containing all compute resources and count, or an error message.
        """
        try:
            logger.info(f"Fetching all compute resources with filters: type={resource_type}, location={location}, price=({min_price}-{max_price}), validation={validation_status}, active={is_active}")
            
            # Build filter query for gateway
            filters = {}
            if resource_type:
                filters["resource_type"] = resource_type
            if location:
                filters["location"] = location
            if min_price is not None:
                filters["hourly_price"] = {"op": ">=", "value": min_price}
            if max_price is not None:
                if "hourly_price" in filters:
                    # If we already have a min_price filter, we need to combine them
                    filters["hourly_price"] = {"op": "and", "conditions": [
                        {"op": ">=", "value": min_price},
                        {"op": "<=", "value": max_price}
                    ]}
                else:
                    filters["hourly_price"] = {"op": "<=", "value": max_price}
            if validation_status:
                filters["validation_status"] = validation_status
            if is_active is not None:
                filters["is_active"] = is_active
            
            # Prepare gateway parameters
            current_gateway_params = gateway_params.copy() if gateway_params else {}
            if filters:
                if "filter_query" in current_gateway_params:
                    try:
                        existing_filters = json.loads(current_gateway_params["filter_query"])
                        existing_filters.update(filters)
                        current_gateway_params["filter_query"] = json.dumps(existing_filters)
                    except json.JSONDecodeError:
                        logger.warning("Could not merge existing filter_query with new criteria. Overwriting.")
                        current_gateway_params["filter_query"] = json.dumps(filters)
                else:
                    current_gateway_params["filter_query"] = json.dumps(filters)
            
            # Fetch compute resources from gateway
            compute_resources = await self.client.list_compute_resources(current_gateway_params)
            
            # Handle authentication errors
            if isinstance(compute_resources, dict) and compute_resources.get("error") == "authentication_failed":
                logger.error("Authentication failed when fetching compute resources")
                return {"success": False, "message": "Authentication failed"}
            
            if not isinstance(compute_resources, list):
                logger.error(f"Unexpected response format from gateway: {type(compute_resources)}")
                return {"success": False, "message": "Failed to retrieve compute resources - unexpected response format"}
            
            logger.info(f"Successfully retrieved {len(compute_resources)} compute resources")
            
            return {
                "success": True,
                "compute_resources": compute_resources,
                "count": len(compute_resources),
                "filters_applied": {
                    "resource_type": resource_type,
                    "location": location,
                    "min_price": min_price,
                    "max_price": max_price,
                    "validation_status": validation_status,
                    "is_active": is_active
                }
            }
            
        except Exception as e:
            logger.error(f"Error fetching all compute resources: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error fetching compute resources: {str(e)}"}

    async def list_compute_resources_with_docker_access(self, 
                                                       resource_type: Optional[str] = None,
                                                       location: Optional[str] = None,
                                                       min_price: Optional[float] = None,
                                                       max_price: Optional[float] = None,
                                                       validation_status: Optional[str] = None,
                                                       is_active: Optional[bool] = None,
                                                       docker_version: Optional[str] = None,
                                                       docker_installed: Optional[bool] = None,
                                                       gateway_params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Get compute resources that have Docker group access (has_docker_group_access: true).
        
        Args:
            resource_type: Filter by resource type (e.g., 'cpu', 'gpu')
            location: Filter by location
            min_price: Filter by minimum hourly price
            max_price: Filter by maximum hourly price
            validation_status: Filter by validation status (e.g., 'verified', 'pending', 'failed')
            is_active: Filter by active status
            docker_version: Filter by specific Docker version
            docker_installed: Filter by Docker installation status
            gateway_params: Additional gateway parameters (e.g., pagination)
            
        Returns:
            Dictionary containing compute resources with Docker access and summary information.
        """
        try:
            logger.info(f"Fetching compute resources with Docker access, filters: type={resource_type}, location={location}, price=({min_price}-{max_price}), validation={validation_status}, active={is_active}, docker_version={docker_version}, docker_installed={docker_installed}")
            
            # First, get all compute resources using the existing method
            all_resources_result = await self.list_all_compute_resources(
                resource_type=resource_type,
                location=location,
                min_price=min_price,
                max_price=max_price,
                validation_status=validation_status,
                is_active=is_active,
                gateway_params=gateway_params
            )
            
            if not all_resources_result["success"]:
                return all_resources_result
            
            all_resources = all_resources_result["compute_resources"]
            
            # Filter resources by Docker group access
            docker_access_resources = []
            docker_status_summary = {
                "total_resources": len(all_resources),
                "with_docker_access": 0,
                "without_docker_access": 0,
                "docker_installed": 0,
                "docker_not_installed": 0,
                "unknown_docker_status": 0,
                "docker_versions": {}
            }
            
            for resource in all_resources:
                monitoring_status = resource.get("monitoring_status", {})
                docker_info = monitoring_status.get("docker", {})
                
                # Check for Docker group access
                has_docker_group_access = docker_info.get("has_docker_group_access", False)
                
                if has_docker_group_access:
                    # Apply additional Docker-specific filters
                    should_include = True
                    
                    # Filter by Docker installation status
                    if docker_installed is not None:
                        is_installed = docker_info.get("installed", False)
                        if docker_installed != is_installed:
                            should_include = False
                    
                    # Filter by Docker version
                    if docker_version is not None and should_include:
                        current_version = docker_info.get("version", "")
                        if docker_version.lower() not in current_version.lower():
                            should_include = False
                    
                    if should_include:
                        docker_access_resources.append(resource)
                        docker_status_summary["with_docker_access"] += 1
                    
                    # Track Docker installation status
                    if docker_info.get("installed", False):
                        docker_status_summary["docker_installed"] += 1
                    else:
                        docker_status_summary["docker_not_installed"] += 1
                        
                    # Track Docker versions
                    version = docker_info.get("version", "unknown")
                    if version in docker_status_summary["docker_versions"]:
                        docker_status_summary["docker_versions"][version] += 1
                    else:
                        docker_status_summary["docker_versions"][version] = 1
                        
                else:
                    docker_status_summary["without_docker_access"] += 1
                    
                # Handle resources with no monitoring status
                if not monitoring_status or not docker_info:
                    docker_status_summary["unknown_docker_status"] += 1
            
            logger.info(f"Found {len(docker_access_resources)} compute resources with Docker access out of {len(all_resources)} total resources")
            
            return {
                "success": True,
                "compute_resources": docker_access_resources,
                "count": len(docker_access_resources),
                "docker_access_count": len(docker_access_resources),
                "filters_applied": {
                    "resource_type": resource_type,
                    "location": location,
                    "min_price": min_price,
                    "max_price": max_price,
                    "validation_status": validation_status,
                    "is_active": is_active,
                    "docker_version": docker_version,
                    "docker_installed": docker_installed,
                    "has_docker_group_access": True  # This is always true for this endpoint
                },
                "docker_status_summary": docker_status_summary
            }
            
        except Exception as e:
            logger.error(f"Error fetching compute resources with Docker access: {str(e)}", exc_info=True)
            return {"success": False, "message": f"Error fetching compute resources with Docker access: {str(e)}"}

    async def _parallel_fetch_bittensor_data(self, miner_ids: List[str], max_concurrent: int = 10) -> Dict[str, Dict[str, Any]]:
        """
        Fetch Bittensor data for multiple miners in parallel.
        
        Args:
            miner_ids: List of miner IDs to fetch Bittensor data for
            max_concurrent: Maximum number of concurrent requests
            
        Returns:
            Dictionary mapping miner_id to Bittensor registration data
        """
        semaphore = asyncio.Semaphore(max_concurrent)
        results = {}
        
        async def fetch_single_bittensor(miner_id: str):
            async with semaphore:
                try:
                    self._api_call_count += 1
                    bt_query_params = {"filter_query": json.dumps({"miner_id": miner_id, "_limit": 1})}
                    bt_regs = await self.client._request("GET", "bittensor_miners", params=bt_query_params)
                    if isinstance(bt_regs, list) and bt_regs:
                        results[miner_id] = bt_regs[0]
                except Exception as e:
                    logger.warning(f"Error fetching Bittensor data for miner {miner_id}: {e}")
        
        # Create tasks for all miners
        tasks = [fetch_single_bittensor(miner_id) for miner_id in miner_ids]
        
        # Run tasks in parallel
        await asyncio.gather(*tasks, return_exceptions=True)
        
        logger.info(f"Parallel fetched Bittensor data for {len(results)}/{len(miner_ids)} miners")
        return results

    async def _parallel_fetch_compute_resources(self, resource_ids: List[str], max_concurrent: int = 15) -> Dict[str, Dict[str, Any]]:
        """
        Fetch compute resources for multiple resource IDs in parallel.
        
        Args:
            resource_ids: List of resource IDs to fetch
            max_concurrent: Maximum number of concurrent requests
            
        Returns:
            Dictionary mapping resource_id to compute resource data
        """
        semaphore = asyncio.Semaphore(max_concurrent)
        results = {}
        
        async def fetch_single_resource(resource_id: str):
            async with semaphore:
                try:
                    self._api_call_count += 1
                    resource_data = await self._safe_get_compute_resource(resource_id)
                    if resource_data:
                        results[resource_id] = resource_data
                except Exception as e:
                    logger.warning(f"Error fetching compute resource {resource_id}: {e}")
        
        # Create tasks for all resource IDs
        tasks = [fetch_single_resource(resource_id) for resource_id in resource_ids]
        
        # Run tasks in parallel
        await asyncio.gather(*tasks, return_exceptions=True)
        
        logger.info(f"Parallel fetched {len(results)}/{len(resource_ids)} compute resources")
        return results
