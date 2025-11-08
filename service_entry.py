"""
Standalone entry point for Miner Service
Creates a FastAPI app with miner service router and validation endpoints
"""
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Import the miner router
from services.miner_service.router import miner_router
# Import the validation router
from services.miner_service.validation_router import router as validation_router

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("miner-service")

# Create FastAPI app
app = FastAPI(
    title="Miner Service",
    description="Standalone Miner Service with Validation Endpoints",
    version="1.0.0",
)

# Setup CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include the miner router
app.include_router(miner_router, prefix="/api/v1")
# Include the validation router (already has /api/v1 prefix)
app.include_router(validation_router, prefix="/api/v1")

# Health check endpoint
@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "miner_service"}

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)

