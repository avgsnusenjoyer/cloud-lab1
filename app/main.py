import json
import os
from fastapi import FastAPI, Depends, HTTPException, Response, status
from pydantic import BaseModel
import redis
from sqlalchemy import create_engine, Column, Integer, String
from sqlalchemy.orm import declarative_base, sessionmaker, Session

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgrespassword@db:5432/appdb",
)
REDIS_URL = os.getenv("REDIS_URL", "redis://redis.local:6379/0")
CACHE_ENABLED = os.getenv("CACHE_ENABLED", "true").lower() == "true"
CACHE_TTL_SECONDS = 45
ITEMS_CACHE_KEY = "items:all:v1"

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

redis_client = redis.Redis.from_url(
    REDIS_URL,
    decode_responses=True,
    socket_connect_timeout=1,
)


class ItemModel(Base):
    __tablename__ = "items"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)


Base.metadata.create_all(bind=engine)

app = FastAPI(title="Device Management API", version="1.1.0")


class ItemCreate(BaseModel):
    name: str
    description: str | None = None


class ItemResponse(ItemCreate):
    id: int

    class Config:
        from_attributes = True


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def cache_get(key: str) -> str | None:
    if not CACHE_ENABLED:
        return None
    try:
        return redis_client.get(key)
    except redis.RedisError:
        return None


def cache_set(key: str, value: str, ttl: int) -> None:
    if not CACHE_ENABLED:
        return
    try:
        redis_client.setex(key, ttl, value)
    except redis.RedisError:
        pass


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/items", response_model=list[ItemResponse])
def get_items(response: Response, db: Session = Depends(get_db)):
    cached = cache_get(ITEMS_CACHE_KEY)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        return json.loads(cached)

    items = db.query(ItemModel).all()
    payload = [ItemResponse.model_validate(item).model_dump() for item in items]
    cache_set(ITEMS_CACHE_KEY, json.dumps(payload), CACHE_TTL_SECONDS)
    response.headers["X-Cache"] = "MISS"
    return payload


@app.get("/items/{item_id}", response_model=ItemResponse)
def get_item(item_id: int, db: Session = Depends(get_db)):
    item = db.query(ItemModel).filter(ItemModel.id == item_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


@app.post("/items", response_model=ItemResponse, status_code=status.HTTP_201_CREATED)
def create_item(item: ItemCreate, db: Session = Depends(get_db)):
    db_item = ItemModel(name=item.name, description=item.description)
    db.add(db_item)
    db.commit()
    db.refresh(db_item)
    return db_item