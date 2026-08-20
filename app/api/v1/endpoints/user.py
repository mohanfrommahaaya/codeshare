"""User organization endpoints"""
import logging
from fastapi import APIRouter, HTTPException, Depends
from app.models import UserOrganizationRequest, UserOrganizationResponse
from app.services.rls_service import RLSService
from app.dependencies import get_rls_service

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/organization", response_model=UserOrganizationResponse)
async def get_user_organization(
    request: UserOrganizationRequest,
    rls_service: RLSService = Depends(get_rls_service)
):
    """
    Get user's organization details
    
    Args:
        request: User email to lookup
        rls_service: RLS service dependency
        
    Returns:
        User's name and organization details
        
    Raises:
        404: User not found in UserSecurity table
        500: Database or system error
    """
    try:
        logger.info(f"Fetching organization details for user: {request.user_email}")
        
        # Get user organizations from RLS service
        user_data = rls_service.get_user_organizations(request.user_email)
        
        logger.info(
            f"Successfully retrieved {len(user_data['organizations'])} "
            f"organization(s) for user: {request.user_email}"
        )
        
        return UserOrganizationResponse(**user_data)
        
    except ValueError as ve:
        # User not found - return 404
        logger.warning(f"User not found: {request.user_email}")
        raise HTTPException(
            status_code=404,
            detail=str(ve)
        )
    except Exception as e:
        # System error - return 500
        logger.error(f"Error fetching user organizations: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch user organization details: {str(e)}"
        )