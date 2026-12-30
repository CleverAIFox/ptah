"""오라클 자원을 만들거나 있는 것을 다시 쓴다(ADR-0013). 여러 번 돌려도 같다.

    just ptah oracle-setup            # 만들고 확인한다
    just ptah oracle-setup --check    # 만들지 않고 확인만 한다

사용자의 브라우저 로그인(`oci session authenticate --profile-name ptah`)으로 돈다.
값과 계정 식별자는 화면, 파일, 명령 인자에 남기지 않는다. 키체인에만 둔다.

- 무료가 아닌 것은 만들지 않는다. 만든 뒤 다시 읽어 무료(Always Free)와 판(26ai)을 본다.
- 앱 사용자는 이 버킷의 객체 읽기·쓰기·지우기, 이 DB의 상태 읽기와 시작만 한다.
  막아야 할 일이 정말 막히는지 해 본다.
- ADMIN은 DB 사용자를 만들 때 한 번만 쓴다. 표는 표 주인이 마이그레이션으로 만든다.
- 예산 알림은 만들지 않는다(ADR-0014).
  무료인지 공식 문서에서 확인하지 못했다(확인 필요).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from . import db, jobs, keychain

PROFILE = "ptah"
REGION = "ap-tokyo-1"
NAME = "ptah"
DB_NAME = "ptah"  # 영문과 숫자만
BUCKET = "ptah-mp3"
APP = "ptah-app"
TABLESPACE = "DATA"


class SetupProblem(Exception):
    """멈춰야 한다. 까닭을 그대로 보인다."""


def say(text: str) -> None:
    """진행을 짧게 보인다. 식별자는 보이지 않는다."""
    print(text, flush=True)


def _need(name: str) -> str:
    value = keychain.read(name)
    if not value:
        raise SetupProblem(
            f"키체인에 {name}이 없어요. python3 infra/new_secrets.py를 먼저 해 주세요"
        )
    return value


def session() -> tuple[dict[str, Any], Any]:
    """브라우저 로그인으로 만든 설정과 서명기."""
    import oci

    try:
        config = oci.config.from_file(profile_name=PROFILE)
    except oci.exceptions.ConfigFileNotFound, oci.exceptions.ProfileNotFound:
        raise SetupProblem(
            f"로그인이 없어요. oci session authenticate --region {REGION}"
            f" --profile-name {PROFILE}"
        ) from None
    token = Path(config["security_token_file"]).expanduser().read_text().strip()
    key = oci.signer.load_private_key_from_file(config["key_file"])
    return config, oci.auth.signers.SecurityTokenSigner(token, key)


def _wait(what: str, get: Callable[[], str], want: str, limit: int = 1800) -> None:
    """만든 직후에는 읽기가 404일 수 있다(IAM은 늦게 퍼진다). 그동안은 기다린다."""
    import oci

    def now_state() -> str:
        try:
            return get()
        except oci.exceptions.ServiceError as e:
            if e.status != 404:
                raise
            return "아직 안 보임"

    start = time.monotonic()
    while (now := now_state()) != want:
        if time.monotonic() - start > limit:
            raise SetupProblem(f"{what}이 {want}가 되지 않았어요({now})")
        time.sleep(10)


def home_region(identity: Any, tenancy: str) -> None:
    """홈 리전이 도쿄인지 본다. 아니면 멈춘다."""
    regions = identity.list_region_subscriptions(tenancy).data
    home = [r.region_name for r in regions if r.is_home_region]
    if home != [REGION]:
        raise SetupProblem("홈 리전이 도쿄가 아니에요. 여기서 멈춥니다")
    say("홈 리전: 도쿄")


def compartment(identity: Any, tenancy: str, check: bool) -> str:
    """구획 ptah."""
    import oci

    found = [
        c
        for c in identity.list_compartments(tenancy, name=NAME).data
        if c.lifecycle_state == "ACTIVE"
    ]
    if found:
        say("구획: 있음")
        return found[0].id
    if check:
        raise SetupProblem("구획이 없어요")
    made = identity.create_compartment(
        oci.identity.models.CreateCompartmentDetails(
            compartment_id=tenancy, name=NAME, description="Ptah 보관함"
        )
    ).data
    _wait(
        "구획",
        lambda: identity.get_compartment(made.id).data.lifecycle_state,
        "ACTIVE",
    )
    say("구획: 만듦")
    return made.id


def database(client: Any, comp: str, check: bool) -> Any:
    """Always Free Autonomous DB(Transaction Processing, 26ai)."""
    import oci

    found = [
        d
        for d in client.list_autonomous_databases(comp, display_name=NAME).data
        if d.lifecycle_state not in ("TERMINATED", "TERMINATING")
    ]
    if not found:
        if check:
            raise SetupProblem("DB가 없어요")
        versions = [
            v.version
            for v in client.list_autonomous_db_versions(comp, db_workload="OLTP").data
            if v.is_free_tier_enabled and str(v.version).startswith("26")
        ]
        if not versions:
            raise SetupProblem("무료로 만들 수 있는 26ai 판이 없어요. 여기서 멈춥니다")
        made = client.create_autonomous_database(
            oci.database.models.CreateAutonomousDatabaseDetails(
                compartment_id=comp,
                display_name=NAME,
                db_name=DB_NAME,
                db_workload="OLTP",
                is_free_tier=True,
                db_version=versions[0],
                admin_password=_need("ptah-db-admin-password"),
                is_mtls_connection_required=True,
                license_model="LICENSE_INCLUDED",
            )
        ).data
        say("DB: 만드는 중(몇 분 걸려요)")
        _wait(
            "DB",
            lambda: client.get_autonomous_database(made.id).data.lifecycle_state,
            "AVAILABLE",
        )
        found = [made]
    d = client.get_autonomous_database(found[0].id).data  # 다시 읽어 본다
    if not d.is_free_tier:
        raise SetupProblem("DB가 무료(Always Free)가 아니에요. 여기서 멈춥니다")
    if not str(d.db_version).startswith("26"):
        raise SetupProblem(f"DB 판이 26ai가 아니에요({d.db_version})")
    if d.db_workload != "OLTP":
        raise SetupProblem("DB가 Transaction Processing이 아니에요")
    say(f"DB: 무료, {d.db_version}, {d.lifecycle_state}")
    return d


def bucket(client: Any, namespace: str, comp: str, check: bool) -> None:
    """비공개 Standard 버킷 하나."""
    import oci

    try:
        b = client.get_bucket(namespace, BUCKET).data
        say("버킷: 있음")
    except oci.exceptions.ServiceError as e:
        if e.status != 404 or check:
            raise
        b = client.create_bucket(
            namespace,
            oci.object_storage.models.CreateBucketDetails(
                name=BUCKET,
                compartment_id=comp,
                public_access_type="NoPublicAccess",
                storage_tier="Standard",
                versioning="Disabled",
                object_events_enabled=False,
            ),
        ).data
        say("버킷: 만듦")
    if b.public_access_type != "NoPublicAccess":
        raise SetupProblem("버킷이 비공개가 아니에요")
    if b.storage_tier != "Standard":
        raise SetupProblem("버킷이 Standard가 아니에요")


def _policy_lines(comp_name: str) -> list[str]:
    """권한 하나에 문장 하나. 조건을 겹쳐 쓰지 않는다."""
    group = APP
    objects = [
        f"Allow group {group} to manage objects in compartment {comp_name}"
        f" where all {{target.bucket.name = '{BUCKET}', request.permission = '{p}'}}"
        for p in (
            "OBJECT_INSPECT",
            "OBJECT_READ",
            "OBJECT_CREATE",
            "OBJECT_OVERWRITE",
            "OBJECT_DELETE",
        )
    ]
    return [
        *objects,
        # 덜 끝난 나눠 올리기의 목록(ListMultipartUploads)은 버킷 권한 BUCKET_READ다
        f"Allow group {group} to read buckets in compartment {comp_name}"
        f" where all {{target.bucket.name = '{BUCKET}',"
        " request.permission = 'BUCKET_READ'}",
        f"Allow group {group} to use autonomous-databases in compartment {comp_name}"
        " where any {request.operation = 'GetAutonomousDatabase',"
        " request.operation = 'StartAutonomousDatabase'}",
    ]


def _service_user(identity: Any, tenancy: str) -> None:
    """앱 사용자를 ID 도메인에 만든다.

    ID 도메인은 사람 사용자에 이메일을 요구하고, 이메일이 없는 서비스 사용자는
    API 열쇠를 가질 수 없다. 그래서 메일을 받지 않는 예약 주소(RFC 2606의 example.com)를
    적고 알림 메일을 보내지 않는다. 콘솔 로그인은 아래에서 끈다.
    """
    import oci

    domains = [d for d in identity.list_domains(tenancy).data if d.type == "DEFAULT"]
    if not domains:
        raise SetupProblem("기본 ID 도메인을 찾지 못했어요")
    client = oci.identity_domains.IdentityDomainsClient(
        identity.base_client.config, domains[0].url, signer=identity.base_client.signer
    )
    m = oci.identity_domains.models
    client.create_user(
        user=m.User(
            schemas=["urn:ietf:params:scim:schemas:core:2.0:User"],
            user_name=APP,
            description="Ptah 앱(최소 권한)",
            name=m.UserName(family_name=APP),
            emails=[
                m.UserEmails(value=f"{APP}@example.com", type="work", primary=True)
            ],
            urn_ietf_params_scim_schemas_oracle_idcs_extension_user_user=(
                m.ExtensionUserUser(bypass_notification=True)
            ),
        )
    )


def _named(items: list[Any]) -> list[Any]:
    """이름 거르기(name=)는 ID 도메인 사용자를 찾지 못한다. 받아서 거른다."""
    return [x for x in items if x.name == APP]


def _found_user(identity: Any, tenancy: str) -> Any:
    start = time.monotonic()
    while not (users := _named(identity.list_users(tenancy).data)):
        if time.monotonic() - start > 300:
            raise SetupProblem("만든 앱 사용자가 보이지 않아요")
        time.sleep(10)
    return users[0]


def app_user(identity: Any, tenancy: str, check: bool) -> tuple[str, str]:
    """앱 사용자와 그룹, 정책, API 열쇠. (사용자 OCID, 열쇠 지문)."""
    import oci
    from cryptography.hazmat.primitives import serialization

    models = oci.identity.models
    users = _named(identity.list_users(tenancy).data)
    if users:
        user = users[0]
    elif check:
        raise SetupProblem("앱 사용자가 없어요")
    else:
        _service_user(identity, tenancy)
        user = _found_user(identity, tenancy)
    # 콘솔 비밀번호, 인증 토큰 등은 끈다. API 열쇠만 쓴다
    identity.update_user_capabilities(
        user.id,
        models.UpdateUserCapabilitiesDetails(
            can_use_console_password=False,
            can_use_api_keys=True,
            can_use_auth_tokens=False,
            can_use_smtp_credentials=False,
            can_use_customer_secret_keys=False,
            can_use_o_auth2_client_credentials=False,
            can_use_db_credentials=False,
        ),
    )
    groups = _named(identity.list_groups(tenancy).data)
    group = (
        groups[0]
        if groups
        else identity.create_group(
            models.CreateGroupDetails(
                compartment_id=tenancy, name=APP, description="Ptah 앱"
            )
        ).data
    )
    members = identity.list_user_group_memberships(
        tenancy, user_id=user.id, group_id=group.id
    ).data
    if not members:
        identity.add_user_to_group(
            models.AddUserToGroupDetails(user_id=user.id, group_id=group.id)
        )
    lines = _policy_lines(NAME)
    policies = _named(identity.list_policies(tenancy).data)
    if policies:
        if sorted(policies[0].statements) != sorted(lines):
            identity.update_policy(
                policies[0].id, models.UpdatePolicyDetails(statements=lines)
            )
    else:
        identity.create_policy(
            models.CreatePolicyDetails(
                compartment_id=tenancy,
                name=APP,
                description="Ptah 앱: 버킷 객체, DB 상태 읽기와 시작만",
                statements=lines,
            )
        )
    pem = base64.b64decode(_need("ptah-oci-api-key"))
    key = serialization.load_pem_private_key(pem, password=None)
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    der = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    fingerprint = ":".join(
        f"{b:02x}" for b in hashlib.md5(der, usedforsecurity=False).digest()
    )
    keys = identity.list_api_keys(user.id).data
    if fingerprint not in [k.fingerprint for k in keys]:
        identity.upload_api_key(user.id, models.CreateApiKeyDetails(key=public))
    for old in keys:  # 재발급한 뒤 남은 옛 열쇠
        if old.fingerprint != fingerprint:
            identity.delete_api_key(user.id, old.fingerprint)
    say("앱 사용자, 그룹, 정책, 열쇠: 맞춤")
    return user.id, fingerprint


def wallet(client: Any, db_id: str) -> None:
    """DB의 mTLS 지갑을 받아 키체인에 둔다. 지갑 비밀번호는 새로 만든다."""
    import oci

    from .oracle import WALLET_NAME, WALLET_PASSWORD_NAME

    password = keychain.read(WALLET_PASSWORD_NAME)
    if not password:
        import secrets
        import string

        alphabet = string.ascii_letters + string.digits
        while True:
            password = "".join(secrets.choice(alphabet) for _ in range(24))
            if (
                any(c.isupper() for c in password)
                and any(c.islower() for c in password)
                and any(c.isdigit() for c in password)
            ):
                break
        keychain.write(WALLET_PASSWORD_NAME, password)
    data = client.generate_autonomous_database_wallet(
        db_id,
        oci.database.models.GenerateAutonomousDatabaseWalletDetails(
            password=password, generate_type="SINGLE"
        ),
    ).data.content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
    if not {"ewallet.pem", "tnsnames.ora"} <= names:
        raise SetupProblem("지갑에 ewallet.pem이나 tnsnames.ora가 없어요")
    keychain.write(WALLET_NAME, base64.b64encode(data).decode())
    say("지갑: 키체인에 둠")


def _connect(user: str, password: str, wallet_zip: bytes, wallet_pw: str) -> Any:
    import oracledb

    with jobs.scratch("지갑") as folder:  # 본인만 읽는 폴더. 끝나면 지운다
        with zipfile.ZipFile(io.BytesIO(wallet_zip)) as z:
            for name in ("ewallet.pem", "tnsnames.ora"):
                target = folder / name
                target.write_bytes(z.read(name))
                target.chmod(0o600)
        return oracledb.connect(
            user=user,
            password=password,
            dsn=f"{DB_NAME}_tp",
            config_dir=folder,
            wallet_location=folder,
            wallet_password=wallet_pw,
        )


def db_users_and_tables() -> list[str]:
    """ADMIN으로 표 주인과 앱 사용자를 만들고, 표 주인으로 마이그레이션한다."""
    import oracledb

    from .oracle import APP_USER, OWNER, WALLET_NAME, WALLET_PASSWORD_NAME

    wallet_zip = base64.b64decode(_need(WALLET_NAME))
    wallet_pw = _need(WALLET_PASSWORD_NAME)
    owner_pw = _need("ptah-db-owner-password")
    app_pw = _need("ptah-db-app-password")
    admin = _connect("ADMIN", _need("ptah-db-admin-password"), wallet_zip, wallet_pw)
    with admin:
        cur = admin.cursor()
        for user, password in ((OWNER, owner_pw), (APP_USER, app_pw)):
            cur.execute("SELECT COUNT(*) FROM dba_users WHERE username = :u", u=user)
            verb = "ALTER" if cur.fetchone()[0] else "CREATE"
            try:
                cur.execute(f'{verb} USER {user} IDENTIFIED BY "{password}"')
            except oracledb.DatabaseError as e:
                if "ORA-28007" not in str(e):  # 같은 비밀번호로 다시 돌림
                    raise
        cur.execute(f"ALTER USER {OWNER} QUOTA UNLIMITED ON {TABLESPACE}")
        cur.execute(
            f"GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW, CREATE TRIGGER,"
            f" CREATE SEQUENCE, CREATE PROCEDURE TO {OWNER}"
        )
        cur.execute(f"GRANT CREATE SESSION TO {APP_USER}")
    say("DB 사용자: 맞춤(ADMIN은 여기서만 씀)")
    owner = _connect(OWNER, owner_pw, wallet_zip, wallet_pw)
    with owner:
        done = db.migrate(owner, APP_USER)
    say(f"마이그레이션: {', '.join(done) if done else '새로 할 것 없음'}")
    app = _connect(APP_USER, app_pw, wallet_zip, wallet_pw)
    with app:
        cur = app.cursor()
        try:
            cur.execute("CREATE TABLE ptah_deny_test (x NUMBER)")
        except Exception:  # noqa: BLE001 - 막혀야 맞다
            say("앱의 DDL: 막힘(맞음)")
        else:
            cur.execute("DROP TABLE ptah_deny_test")
            raise SetupProblem("앱 사용자가 표를 만들 수 있어요. 여기서 멈춥니다")
    return done


def save_config(config: dict[str, Any]) -> None:
    """앱이 쓸 계정 식별자를 키체인에 둔다(JSON을 base64로)."""
    from .objects import CONFIG_NAME

    raw = json.dumps(config, sort_keys=True).encode()
    keychain.write(CONFIG_NAME, base64.b64encode(raw).decode())
    say("앱 설정: 키체인에 둠")


def denied(fn: Callable[[], object]) -> bool:
    """막혔으면 참."""
    import oci

    try:
        fn()
    except oci.exceptions.ServiceError as e:
        # 버킷 만들기는 권한이 없어도 「이미 있거나 권한이 없음」(409)으로 답한다.
        # 정말 없는지는 main이 관리자 로그인으로 다시 본다
        return e.status in (401, 403, 404) or (
            e.status == 409 and e.code == "BucketAlreadyExists"
        )
    return False


def check_app(config: dict[str, Any]) -> None:
    """앱 사용자로 되는 일과 막힐 일을 해 본다. 정책이 퍼지기까지 몇 분 기다린다."""
    import oci

    from .objects import OciObjects, oci_config

    full = oci_config()
    sdk = {
        k: full[k] for k in ("user", "tenancy", "fingerprint", "region", "key_content")
    }
    storage = oci.object_storage.ObjectStorageClient(sdk)
    database_ = oci.database.DatabaseClient(sdk)
    identity = oci.identity.IdentityClient(sdk)
    data = b"ptah-permission-check"
    key = hashlib.sha256(data).hexdigest()
    start = time.monotonic()
    while True:
        try:
            objects = OciObjects(full)
            with jobs.scratch("권한확인") as folder:
                probe = folder / "probe"
                probe.write_bytes(data)
                objects.put(key, probe)
            assert objects.get(key) == data
            r = objects.ranged(key, 2, 5)
            assert (r.status, b"".join(r.body)) == (206, data[2:6])
            objects.delete([key])
            objects.abort_uploads(24 * 3600)  # 덜 끝난 나눠 올리기 목록
            state = database_.get_autonomous_database(config["db_id"]).data
            break
        except Exception:
            if time.monotonic() - start > 600:
                raise
            say("정책이 퍼지기를 기다리는 중")
            time.sleep(30)
    say("앱이 할 일: 객체 올리기·받기·범위·지우기, 나눠 올리기 목록, DB 상태 읽기 됨")
    models = oci.database.models
    must_fail = {
        "버킷 목록": lambda: storage.list_buckets(
            config["namespace"], config["compartment"]
        ),
        "버킷 만들기": lambda: storage.create_bucket(
            config["namespace"],
            oci.object_storage.models.CreateBucketDetails(
                name="ptah-deny-test", compartment_id=config["compartment"]
            ),
        ),
        "DB 바꾸기": lambda: database_.update_autonomous_database(
            config["db_id"],
            models.UpdateAutonomousDatabaseDetails(display_name=state.display_name),
        ),
        # 시작과 같은 권한(UPDATE)이다. request.operation이 시작만 열어 두는지 본다
        "DB 멈추기": lambda: database_.stop_autonomous_database(config["db_id"]),
        "사용자 목록": lambda: identity.list_users(config["tenancy"]),
    }
    leaked = [name for name, fn in must_fail.items() if not denied(fn)]
    if leaked:
        raise SetupProblem(
            f"앱 사용자에게 막혀야 할 일이 열려 있어요: {', '.join(leaked)}"
        )
    say(f"앱에 막힌 일: {', '.join(must_fail)} 모두 막힘(맞음)")


def main(argv: list[str]) -> int:
    """만들고 확인한다."""
    import oci

    check = "--check" in argv
    try:
        config, signer = session()
        tenancy = config["tenancy"]
        identity = oci.identity.IdentityClient(config, signer=signer)
        home_region(identity, tenancy)
        comp = compartment(identity, tenancy, check)
        database_client = oci.database.DatabaseClient(config, signer=signer)
        d = database(database_client, comp, check)
        storage = oci.object_storage.ObjectStorageClient(config, signer=signer)
        namespace = str(cast(Any, storage.get_namespace()).data)
        bucket(storage, namespace, comp, check)
        user, fingerprint = app_user(identity, tenancy, check)
        app_config = {
            "user": user,
            "tenancy": tenancy,
            "fingerprint": fingerprint,
            "region": REGION,
            "namespace": namespace,
            "bucket": BUCKET,
            "compartment": comp,
            "db_id": d.id,
            "dsn": f"{DB_NAME}_tp",
        }
        save_config(app_config)
        if not check:
            wallet(database_client, d.id)
        db_users_and_tables()
        check_app(app_config)
        listed = cast(Any, storage.list_buckets(namespace, comp)).data
        names = [b.name for b in listed]
        if names != [BUCKET]:
            raise SetupProblem("앱 사용자가 버킷을 만든 것 같아요. 여기서 멈춥니다")
        say("버킷: ptah-mp3 하나뿐(맞음)")
    except SetupProblem as e:
        say(f"멈춤: {e}")
        return 1
    except oci.exceptions.ServiceError as e:  # 식별자가 담긴 본문은 보이지 않는다
        say(f"멈춤: 오라클이 거절했어요({e.status} {e.code}, {e.operation_name})")
        return 1
    say("끝")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# 마이그레이션만 할 때 필요한 키체인 항목. 값은 읽기만 하고 출력하지 않는다
MIGRATE_NEEDS = (
    "ptah-db-wallet",
    "ptah-db-wallet-password",
    "ptah-db-owner-password",
    "ptah-db-app-password",
    "ptah-oci-config",
    "ptah-oci-api-key",
)


def _counts(owner: Any) -> dict[str, int]:
    """표마다 줄 수. 표가 아직 없으면 뺀다."""
    cur = owner.cursor()
    cur.execute("SELECT LOWER(table_name) FROM user_tables")
    present = {r[0] for r in cur.fetchall()}
    out: dict[str, int] = {}
    for table in db.APP_TABLES:
        if table in present:
            cur.execute(f"SELECT COUNT(*) FROM {table}")
            out[table] = int(cur.fetchone()[0])
    return out


def migrate_only(
    connect: Callable[[], Any] | None = None,
    wake: Callable[[], None] | None = None,
    app: str | None = None,
) -> int:
    """`just ptah migrate`: 키체인의 지갑과 표 주인 비밀번호로 마이그레이션만 한다.

    브라우저 로그인과 자원 확인(oracle-setup)은 하지 않는다. 멈춘 DB는 앱처럼 깨운다.
    적용 전과 뒤에 표마다 줄 수를 보인다(값은 보이지 않는다). 원래 있던 표의 줄 수가
    달라지면 실패로 끝낸다.
    """
    from .oracle import APP_USER, OWNER, WALLET_NAME, WALLET_PASSWORD_NAME, Database

    missing = [n for n in MIGRATE_NEEDS if not keychain.read(n)]
    if missing:
        say(f"✕ 키체인에 없어요: {', '.join(missing)}")
        return 1
    say("키체인: 필요한 항목이 모두 있어요")

    def wake_real() -> None:
        database = Database()
        try:
            database.open(lambda text, done: say(f"{text} {done:.0%}"))
        finally:
            database.close()

    def connect_real() -> Any:
        return _connect(
            OWNER,
            _need("ptah-db-owner-password"),
            base64.b64decode(_need(WALLET_NAME)),
            _need(WALLET_PASSWORD_NAME),
        )

    (wake or wake_real)()
    owner = (connect or connect_real)()
    with owner:
        before = _counts(owner)
        done = db.migrate(owner, app or APP_USER)
        after = _counts(owner)
    say(f"마이그레이션: {', '.join(done) if done else '새로 할 것 없음'}")
    changed = [t for t, n in before.items() if after.get(t) != n]
    for table, n in after.items():
        mark = "새 표" if table not in before else ("✕" if table in changed else "같음")
        say(f"  {table}: {before.get(table, 0)} → {n} ({mark})")
    if changed:
        say(f"✕ 줄 수가 달라졌어요: {', '.join(changed)}")
        return 1
    say("✓ 원래 표의 줄 수가 그대로예요")
    return 0
