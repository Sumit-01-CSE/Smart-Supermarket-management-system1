from datetime import datetime, timezone, timedelta
import logging
import os
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional
import uuid

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from database import (
    Base,
    CartItemModel,
    CartModel,
    CategoryModel,
    CouponModel,
    OrderItemModel,
    OrderModel,
    ProductModel,
    ReviewModel,
    UserModel,
)


ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / ".env")

# Database connection ---------------------------------------------------------
database_url = os.environ.get("DATABASE_URL")
if not database_url:
    sqlite_path = ROOT_DIR / "supermarket.db"
    database_url = f"sqlite+aiosqlite:///{sqlite_path.as_posix()}"

engine = create_async_engine(database_url, echo=False, future=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# Security -------------------------------------------------------------------
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()
SECRET_KEY = os.environ.get(
    "JWT_SECRET_KEY", "your-secret-key-change-in-production-" + str(uuid.uuid4())
)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days

# FastAPI --------------------------------------------------------------------
app = FastAPI()
api_router = APIRouter(prefix="/api")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


def isoformat(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


# ==================== Pydantic MODELS =======================================
class UserBase(BaseModel):
    email: EmailStr
    username: str


class UserCreate(UserBase):
    password: str


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class User(UserBase):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    role: str = "user"
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    addresses: List[Dict[str, str]] = []


class Token(BaseModel):
    access_token: str
    token_type: str
    user: User


class ProductBase(BaseModel):
    name: str
    description: str
    price: float
    category: str
    stock: int
    images: List[str] = []


class ProductCreate(ProductBase):
    pass


class Product(ProductBase):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    ratings: float = 0.0
    reviews_count: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CategoryBase(BaseModel):
    name: str
    description: str = ""


class Category(CategoryBase):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))


class ReviewBase(BaseModel):
    product_id: str
    rating: int
    comment: str


class Review(ReviewBase):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    username: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CartItem(BaseModel):
    product_id: str
    quantity: int


class Cart(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    items: List[CartItem] = []
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class OrderItem(BaseModel):
    product_id: str
    product_name: str
    quantity: int
    price: float


class OrderCreate(BaseModel):
    shipping_address: Dict[str, str]
    payment_method: str


class Order(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    items: List[OrderItem]
    total: float
    status: str = "pending"
    shipping_address: Dict[str, str]
    payment_method: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CouponBase(BaseModel):
    code: str
    discount_percent: float
    valid_until: str


class Coupon(CouponBase):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    active: bool = True


# ==================== HELPERS ===============================================
def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def user_to_schema(user_model: UserModel) -> User:
    return User(
        id=user_model.id,
        email=user_model.email,
        username=user_model.username,
        role=user_model.role,
        created_at=isoformat(user_model.created_at),
        addresses=user_model.addresses or [],
    )


def product_to_schema(product_model: ProductModel) -> Product:
    return Product(
        id=product_model.id,
        name=product_model.name,
        description=product_model.description,
        price=product_model.price,
        category=product_model.category,
        stock=product_model.stock,
        images=product_model.images or [],
        ratings=product_model.ratings,
        reviews_count=product_model.reviews_count,
        created_at=isoformat(product_model.created_at),
    )


def category_to_schema(category_model: CategoryModel) -> Category:
    return Category(
        id=category_model.id, name=category_model.name, description=category_model.description
    )


def review_to_schema(review_model: ReviewModel) -> Review:
    return Review(
        id=review_model.id,
        product_id=review_model.product_id,
        user_id=review_model.user_id,
        username=review_model.username,
        rating=review_model.rating,
        comment=review_model.comment,
        created_at=isoformat(review_model.created_at),
    )


def order_to_schema(order_model: OrderModel) -> Order:
    order_items = [
        OrderItem(
            product_id=item.product_id,
            product_name=item.product_name,
            quantity=item.quantity,
            price=item.price,
        )
        for item in order_model.items
    ]
    return Order(
        id=order_model.id,
        user_id=order_model.user_id,
        items=order_items,
        total=order_model.total,
        status=order_model.status,
        shipping_address=order_model.shipping_address,
        payment_method=order_model.payment_method,
        created_at=isoformat(order_model.created_at),
    )


def cart_to_schema(cart_model: CartModel) -> Cart:
    items = [
        CartItem(product_id=item.product_id, quantity=item.quantity) for item in cart_model.items
    ]
    return Cart(
        user_id=cart_model.user_id,
        items=items,
        updated_at=isoformat(cart_model.updated_at),
    )


def coupon_to_schema(coupon_model: CouponModel) -> Coupon:
    return Coupon(
        id=coupon_model.id,
        code=coupon_model.code,
        discount_percent=coupon_model.discount_percent,
        valid_until=isoformat(coupon_model.valid_until),
        active=coupon_model.active,
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    session: AsyncSession = Depends(get_db),
) -> User:
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: Optional[str] = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid token")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

    result = await session.execute(select(UserModel).where(UserModel.id == user_id))
    user_model = result.scalar_one_or_none()
    if not user_model:
        raise HTTPException(status_code=401, detail="User not found")

    return user_to_schema(user_model)


async def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


async def fetch_user_model(session: AsyncSession, user_id: str) -> UserModel:
    result = await session.execute(select(UserModel).where(UserModel.id == user_id))
    user_model = result.scalar_one_or_none()
    if not user_model:
        raise HTTPException(status_code=404, detail="User not found")
    return user_model


async def fetch_cart(session: AsyncSession, user_id: str, create: bool = False) -> Optional[CartModel]:
    result = await session.execute(
        select(CartModel)
            .where(CartModel.user_id == user_id)
            .options(selectinload(CartModel.items))
    )
    cart = result.scalar_one_or_none()
    if not cart and create:
        cart = CartModel(user_id=user_id, updated_at=datetime.now(timezone.utc))
        session.add(cart)
        await session.flush()
        await session.refresh(cart)
    return cart


# ==================== AUTH ROUTES ===========================================
@api_router.post("/auth/register", response_model=Token)
async def register(user_data: UserCreate, session: AsyncSession = Depends(get_db)):
    existing = await session.execute(select(UserModel).where(UserModel.email == user_data.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    user_model = UserModel(
        email=user_data.email,
        username=user_data.username,
        password=hash_password(user_data.password),
        role="user",
    )
    session.add(user_model)
    await session.commit()
    await session.refresh(user_model)

    token = create_access_token({"sub": user_model.id})
    return Token(access_token=token, token_type="bearer", user=user_to_schema(user_model))


@api_router.post("/auth/login", response_model=Token)
async def login(credentials: UserLogin, session: AsyncSession = Depends(get_db)):
    result = await session.execute(select(UserModel).where(UserModel.email == credentials.email))
    user_model = result.scalar_one_or_none()
    if not user_model or not verify_password(credentials.password, user_model.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token = create_access_token({"sub": user_model.id})
    return Token(access_token=token, token_type="bearer", user=user_to_schema(user_model))


@api_router.get("/auth/me", response_model=User)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user


# ==================== PRODUCT ROUTES ========================================
@api_router.get("/products", response_model=List[Product])
async def get_products(
    category: Optional[str] = None,
    search: Optional[str] = None,
    session: AsyncSession = Depends(get_db),
):
    stmt = select(ProductModel)
    if category:
        stmt = stmt.where(ProductModel.category == category)
    if search:
        pattern = f"%{search}%"
        stmt = stmt.where(
            or_(ProductModel.name.ilike(pattern), ProductModel.description.ilike(pattern))
        )
    result = await session.execute(stmt)
    products = result.scalars().all()
    return [product_to_schema(product) for product in products]


@api_router.get("/products/{product_id}", response_model=Product)
async def get_product(product_id: str, session: AsyncSession = Depends(get_db)):
    result = await session.execute(select(ProductModel).where(ProductModel.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product_to_schema(product)


@api_router.post("/products", response_model=Product)
async def create_product(
    product_data: ProductCreate,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin  # unused but ensures dependency runs
    product_model = ProductModel(**product_data.model_dump())
    session.add(product_model)
    await session.commit()
    await session.refresh(product_model)
    return product_to_schema(product_model)


@api_router.put("/products/{product_id}", response_model=Product)
async def update_product(
    product_id: str,
    product_data: ProductCreate,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    result = await session.execute(select(ProductModel).where(ProductModel.id == product_id))
    product_model = result.scalar_one_or_none()
    if not product_model:
        raise HTTPException(status_code=404, detail="Product not found")

    for key, value in product_data.model_dump().items():
        setattr(product_model, key, value)

    await session.commit()
    await session.refresh(product_model)
    return product_to_schema(product_model)


@api_router.delete("/products/{product_id}")
async def delete_product(
    product_id: str,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    result = await session.execute(select(ProductModel).where(ProductModel.id == product_id))
    product_model = result.scalar_one_or_none()
    if not product_model:
        raise HTTPException(status_code=404, detail="Product not found")
    await session.delete(product_model)
    await session.commit()
    return {"message": "Product deleted"}


# ==================== CATEGORY ROUTES =======================================
@api_router.get("/categories", response_model=List[Category])
async def get_categories(session: AsyncSession = Depends(get_db)):
    result = await session.execute(select(CategoryModel))
    categories = result.scalars().all()
    return [category_to_schema(category) for category in categories]


@api_router.post("/categories", response_model=Category)
async def create_category(
    category_data: CategoryBase,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    category_model = CategoryModel(**category_data.model_dump())
    session.add(category_model)
    await session.commit()
    await session.refresh(category_model)
    return category_to_schema(category_model)


# ==================== CART ROUTES ===========================================
@api_router.get("/cart", response_model=Cart)
async def get_cart(current_user: User = Depends(get_current_user), session: AsyncSession = Depends(get_db)):
    cart_model = await fetch_cart(session, current_user.id)
    if not cart_model:
        return Cart(user_id=current_user.id, items=[], updated_at=datetime.now(timezone.utc).isoformat())
    return cart_to_schema(cart_model)


@api_router.post("/cart/add", response_model=Cart)
async def add_to_cart(
    item: CartItem,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cart_model = await fetch_cart(session, current_user.id, create=True)
    for cart_item in cart_model.items:
        if cart_item.product_id == item.product_id:
            cart_item.quantity += item.quantity
            break
    else:
        session.add(CartItemModel(cart_id=cart_model.id, product_id=item.product_id, quantity=item.quantity))

    cart_model.updated_at = datetime.now(timezone.utc)
    await session.commit()
    updated_cart = await fetch_cart(session, current_user.id)
    return cart_to_schema(updated_cart)


@api_router.post("/cart/update", response_model=Cart)
async def update_cart_item(
    item: CartItem,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cart_model = await fetch_cart(session, current_user.id)
    if not cart_model:
        raise HTTPException(status_code=404, detail="Cart not found")
    for cart_item in cart_model.items:
        if cart_item.product_id == item.product_id:
            cart_item.quantity = item.quantity
            break
    else:
        raise HTTPException(status_code=404, detail="Item not found in cart")
    cart_model.updated_at = datetime.now(timezone.utc)
    await session.commit()
    updated_cart = await fetch_cart(session, current_user.id)
    return cart_to_schema(updated_cart)


@api_router.delete("/cart/remove/{product_id}", response_model=Cart)
async def remove_from_cart(
    product_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cart_model = await fetch_cart(session, current_user.id)
    if not cart_model:
        raise HTTPException(status_code=404, detail="Cart not found")
    removed = False
    for cart_item in list(cart_model.items):
        if cart_item.product_id == product_id:
            await session.delete(cart_item)
            removed = True
    if not removed:
        raise HTTPException(status_code=404, detail="Item not found in cart")
    cart_model.updated_at = datetime.now(timezone.utc)
    await session.commit()
    updated_cart = await fetch_cart(session, current_user.id)
    return cart_to_schema(updated_cart)


@api_router.delete("/cart/clear")
async def clear_cart(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cart_model = await fetch_cart(session, current_user.id)
    if cart_model:
        for cart_item in list(cart_model.items):
            await session.delete(cart_item)
        cart_model.updated_at = datetime.now(timezone.utc)
        await session.commit()
    return {"message": "Cart cleared"}


# ==================== ORDER ROUTES ==========================================
@api_router.post("/orders", response_model=Order)
async def create_order(
    order_data: OrderCreate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    cart_model = await fetch_cart(session, current_user.id)
    if not cart_model or not cart_model.items:
        raise HTTPException(status_code=400, detail="Cart is empty")

    product_ids = [item.product_id for item in cart_model.items]
    products_result = await session.execute(
        select(ProductModel).where(ProductModel.id.in_(product_ids))
    )
    products = {product.id: product for product in products_result.scalars()}

    order_items: List[OrderItemModel] = []
    total = 0.0
    for cart_item in cart_model.items:
        product = products.get(cart_item.product_id)
        if not product:
            continue
        total += product.price * cart_item.quantity
        order_items.append(
            OrderItemModel(
                product_id=product.id,
                product_name=product.name,
                quantity=cart_item.quantity,
                price=product.price,
            )
        )

    if not order_items:
        raise HTTPException(status_code=400, detail="Cart items unavailable")

    order_model = OrderModel(
        user_id=current_user.id,
        items=order_items,
        total=total,
        shipping_address=order_data.shipping_address,
        payment_method=order_data.payment_method,
    )
    session.add(order_model)

    for cart_item in list(cart_model.items):
        await session.delete(cart_item)
    cart_model.updated_at = datetime.now(timezone.utc)

    await session.commit()
    await session.refresh(order_model, attribute_names=["items"])
    return order_to_schema(order_model)


@api_router.get("/orders", response_model=List[Order])
async def get_orders(current_user: User = Depends(get_current_user), session: AsyncSession = Depends(get_db)):
    stmt = select(OrderModel).options(selectinload(OrderModel.items))
    if current_user.role != "admin":
        stmt = stmt.where(OrderModel.user_id == current_user.id)
    result = await session.execute(stmt.order_by(OrderModel.created_at.desc()))
    orders = result.scalars().unique().all()
    return [order_to_schema(order) for order in orders]


@api_router.get("/orders/{order_id}", response_model=Order)
async def get_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    result = await session.execute(
        select(OrderModel)
        .where(OrderModel.id == order_id)
        .options(selectinload(OrderModel.items))
    )
    order_model = result.scalar_one_or_none()
    if not order_model:
        raise HTTPException(status_code=404, detail="Order not found")
    if current_user.role != "admin" and order_model.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")
    return order_to_schema(order_model)


@api_router.put("/orders/{order_id}/status")
async def update_order_status(
    order_id: str,
    status: str,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    result = await session.execute(select(OrderModel).where(OrderModel.id == order_id))
    order_model = result.scalar_one_or_none()
    if not order_model:
        raise HTTPException(status_code=404, detail="Order not found")
    order_model.status = status
    await session.commit()
    return {"message": "Order status updated"}


# ==================== REVIEW ROUTES =========================================
@api_router.post("/reviews", response_model=Review)
async def create_review(
    review_data: ReviewBase,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    review_model = ReviewModel(
        product_id=review_data.product_id,
        user_id=current_user.id,
        username=current_user.username,
        rating=review_data.rating,
        comment=review_data.comment,
    )
    session.add(review_model)
    await session.flush()

    stats = await session.execute(
        select(func.avg(ReviewModel.rating), func.count(ReviewModel.id)).where(
            ReviewModel.product_id == review_data.product_id
        )
    )
    avg_rating, review_count = stats.one()
    result = await session.execute(
        select(ProductModel).where(ProductModel.id == review_data.product_id)
    )
    product_model = result.scalar_one_or_none()
    if product_model:
        product_model.ratings = float(avg_rating) if avg_rating is not None else 0.0
        product_model.reviews_count = review_count or 0

    await session.commit()
    await session.refresh(review_model)
    return review_to_schema(review_model)


@api_router.get("/reviews/{product_id}", response_model=List[Review])
async def get_product_reviews(product_id: str, session: AsyncSession = Depends(get_db)):
    result = await session.execute(
        select(ReviewModel).where(ReviewModel.product_id == product_id)
    )
    reviews = result.scalars().all()
    return [review_to_schema(review) for review in reviews]


# ==================== ADMIN ROUTES ==========================================
@api_router.get("/admin/users", response_model=List[User])
async def get_users(admin: User = Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    _ = admin
    result = await session.execute(select(UserModel))
    users = result.scalars().all()
    return [user_to_schema(user) for user in users]


@api_router.put("/admin/users/{user_id}/role")
async def update_user_role(
    user_id: str,
    role: str,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    user_model = await fetch_user_model(session, user_id)
    user_model.role = role
    await session.commit()
    return {"message": "User role updated"}


@api_router.get("/admin/dashboard")
async def get_dashboard_stats(admin: User = Depends(get_current_admin), session: AsyncSession = Depends(get_db)):
    _ = admin
    total_users = await session.scalar(select(func.count(UserModel.id)))
    total_products = await session.scalar(select(func.count(ProductModel.id)))
    total_orders = await session.scalar(select(func.count(OrderModel.id)))
    revenue_result = await session.execute(select(func.coalesce(func.sum(OrderModel.total), 0.0)))
    total_revenue = revenue_result.scalar_one()
    low_stock_result = await session.scalar(
        select(func.count(ProductModel.id)).where(ProductModel.stock < 10)
    )
    return {
        "total_users": total_users or 0,
        "total_products": total_products or 0,
        "total_orders": total_orders or 0,
        "total_revenue": float(total_revenue or 0.0),
        "low_stock_products": low_stock_result or 0,
    }


# ==================== COUPONS ===============================================
@api_router.get("/coupons", response_model=List[Coupon])
async def get_coupons(session: AsyncSession = Depends(get_db)):
    result = await session.execute(select(CouponModel).where(CouponModel.active.is_(True)))
    coupons = result.scalars().all()
    return [coupon_to_schema(coupon) for coupon in coupons]


@api_router.post("/coupons", response_model=Coupon)
async def create_coupon(
    coupon_data: CouponBase,
    admin: User = Depends(get_current_admin),
    session: AsyncSession = Depends(get_db),
):
    _ = admin
    valid_until = datetime.fromisoformat(coupon_data.valid_until)
    if valid_until.tzinfo is None:
        valid_until = valid_until.replace(tzinfo=timezone.utc)
    coupon_model = CouponModel(
        code=coupon_data.code,
        discount_percent=coupon_data.discount_percent,
        valid_until=valid_until,
        active=True,
    )
    session.add(coupon_model)
    await session.commit()
    await session.refresh(coupon_model)
    return coupon_to_schema(coupon_model)


# ==================== APP LIFECYCLE & CONFIG ================================
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def on_startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@app.on_event("shutdown")
async def on_shutdown():
    await engine.dispose()

