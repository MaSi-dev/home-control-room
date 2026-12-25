"""/api/users and /api/people"""

from fastapi import APIRouter

from home_control_room.server import accounts
from home_control_room.server.api.access import Admin, Database, PasswordChecks, Resident
from home_control_room.server.api.models import (
    PasswordResetRequest,
    Person,
    PersonList,
    User,
    UserChangeRequest,
    UserCreateRequest,
    UserList,
)

router = APIRouter()


@router.get("/people")
def get_people(current: Resident, pool: Database) -> PersonList:
    with pool.connection() as connection:
        users = accounts.all_users(connection)
    active = [Person(id=user.id, display_name=user.display_name) for user in users if user.active]
    return PersonList(items=active)


@router.get("/users")
def get_users(current: Admin, pool: Database) -> UserList:
    with pool.connection() as connection:
        return UserList(items=[User.of(user) for user in accounts.all_users(connection)])


@router.post("/users", status_code=201)
def create_user(
    body: UserCreateRequest, current: Admin, pool: Database, passwords: PasswordChecks
) -> User:
    with passwords.slot() as hasher:
        password_hash = hasher.hash(body.password)
    with pool.connection() as connection:
        user = accounts.create(
            connection,
            current.user.id,
            username=body.username,
            display_name=body.display_name,
            role=body.role,
            password_hash=password_hash,
        )
    return User.of(user)


@router.patch("/users/{user_id}")
def change_user(user_id: int, body: UserChangeRequest, current: Admin, pool: Database) -> User:
    with pool.connection() as connection:
        return User.of(accounts.change(connection, current.user.id, user_id, body))


@router.put("/users/{user_id}/password", status_code=204)
def reset_password(
    user_id: int,
    body: PasswordResetRequest,
    current: Admin,
    pool: Database,
    passwords: PasswordChecks,
) -> None:
    with passwords.slot() as hasher:
        password_hash = hasher.hash(body.password)
    with pool.connection() as connection:
        accounts.set_temporary_password(connection, current.user.id, user_id, password_hash)
