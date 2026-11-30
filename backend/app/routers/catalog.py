from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select

from ..data.catalog import CATALOG, CATALOG_BY_NAME
from ..deps import CurrentUser, DbSession
from ..models import Recipe
from ..schemas import CatalogAddIn, CatalogRecipeOut, IngredientIn, RecipeOut
from ..services import activity
from ..services.matching import find_conflicts
from ..services.nutrition import recipe_nutrition
from ..services.pricing import cost_per_serving
from .recipes import all_restrictions, to_recipe_out

router = APIRouter(prefix="/api/catalog", tags=["recipe collection"])


@router.get("", response_model=list[CatalogRecipeOut])
def list_catalog(db: DbSession, user: CurrentUser):
    """Every built-in recipe, with cost, macros, diet/allergy conflicts and whether it's
    already in the user's library."""
    restrictions = all_restrictions(db, user)
    library = {
        name.lower() for name in db.scalars(select(Recipe.name).where(Recipe.user_id == user.id))
    }
    out = []
    for entry in sorted(CATALOG, key=lambda e: e.name.lower()):
        model = entry.to_model()
        out.append(
            CatalogRecipeOut(
                name=entry.name,
                description=entry.description,
                instructions=entry.instructions,
                meal_types=list(entry.meal_types),
                servings=entry.servings,
                prep_minutes=entry.prep_minutes,
                ingredients=[
                    IngredientIn(name=n, quantity=q, unit=u) for n, q, u in entry.ingredients
                ],
                cost_per_serving=cost_per_serving(model),
                nutrition=recipe_nutrition(model),
                conflicts=find_conflicts(model, restrictions),
                in_library=entry.name.lower() in library,
            )
        )
    return out


@router.post("/add", response_model=RecipeOut, status_code=status.HTTP_201_CREATED)
def add_to_library(payload: CatalogAddIn, request: Request, db: DbSession, user: CurrentUser):
    """Copy a built-in recipe into the user's library."""
    entry = CATALOG_BY_NAME.get(payload.name.lower())
    if entry is None:
        raise HTTPException(status_code=404, detail="Recipe not found")
    if db.scalar(
        select(Recipe).where(
            Recipe.user_id == user.id, func.lower(Recipe.name) == entry.name.lower()
        )
    ):
        raise HTTPException(status_code=409, detail=f'"{entry.name}" is already in your recipes')
    recipe = entry.to_model()
    recipe.user_id = user.id
    db.add(recipe)
    activity.record(db, request, user, activity.CATALOG_ADD)
    db.commit()
    db.refresh(recipe)
    return to_recipe_out(recipe, all_restrictions(db, user))
