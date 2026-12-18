import json
from typing import Any

import pyodbc

from app.core.db import get_connection


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _etag(raw: bytes) -> str:
    return raw.hex()


def _from_etag(etag: str) -> bytes:
    try:
        return bytes.fromhex(etag)
    except ValueError:
        raise Conflict("ETag invalido.")


def _write_audit(cursor, *, user: dict, evento: str, entidad: str,
                 entidad_id: str | None, resultado: str = "SUCCESS",
                 ip: str | None = None, detalle: dict | None = None) -> None:
    cursor.execute(
        """
        INSERT INTO dbo.App_Finanzas_Pricing_Auditoria
            (UsuarioEmail, Rol, Evento, Entidad, EntidadId, Resultado, Ip, DetalleJson)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        user["email"], user.get("role"), evento, entidad, entidad_id, resultado, ip,
        json.dumps(detalle, ensure_ascii=False) if detalle else None,
    )


# ───────────────────────── Cotizaciones ─────────────────────────

_COT_COLS = """
    IdCotizacion, Codigo, Fecha, UnidadComercial, Cliente, Pm, Programa, Estado,
    PrecioMinAprobado, PrecioTarget, CreadoPor, CreadoEnUtc, ModificadoPor, ModificadoEnUtc, RowVer
"""


# Ultima solicitud de aprobacion de cada cotizacion: la base es la fuente de verdad de quien la envio, a quien
# y como termino, para que todos los navegadores vean lo mismo (antes vivia solo en el navegador de quien envio).
_ULTIMA_APROBACION = """
    OUTER APPLY (
        SELECT TOP 1 a.IdPublico AS ApIdPublico, a.Estado AS ApEstado, a.Solicitante AS ApSolicitante,
               a.SolicitadoEnUtc AS ApSolicitadoEnUtc, a.AprobadorAsignado AS ApAprobadorAsignado,
               a.DecididoPor AS ApDecididoPor, a.DecididoEnUtc AS ApDecididoEnUtc, a.Comentario AS ApComentario,
               a.PrecioMin AS ApPrecioMin, a.PrecioTarget AS ApPrecioTarget, a.HuellaPrecios AS ApHuellaPrecios
        FROM dbo.App_Finanzas_Pricing_Aprobacion a
        WHERE a.IdCotizacion = c.IdCotizacion
        ORDER BY a.SolicitadoEnUtc DESC, a.IdAprobacion DESC
    ) ap
"""


def _ultima_aprobacion(row) -> dict[str, Any] | None:
    if getattr(row, "ApIdPublico", None) is None:
        return None
    iso = lambda v: v.isoformat() if v is not None else None  # noqa: E731
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    return {
        "id_publico": str(row.ApIdPublico).lower(),
        "estado": row.ApEstado,
        "solicitante": row.ApSolicitante,
        "solicitado_en": iso(row.ApSolicitadoEnUtc),
        "aprobador_asignado": row.ApAprobadorAsignado,
        "decidido_por": row.ApDecididoPor,
        "decidido_en": iso(row.ApDecididoEnUtc),
        "comentario": row.ApComentario,
        "precio_min": num(row.ApPrecioMin),
        "precio_target": num(row.ApPrecioTarget),
        "huella_precios": row.ApHuellaPrecios,
    }


def _cot_row(row, with_snapshot: bool = False) -> dict[str, Any]:
    data = {
        "id": row.IdCotizacion,
        "codigo": row.Codigo,
        "fecha": row.Fecha.isoformat(),
        "unidad_comercial": row.UnidadComercial,
        "cliente": row.Cliente,
        "pm": row.Pm,
        "programa": row.Programa,
        "estado": row.Estado,
        "precio_min_aprobado": float(row.PrecioMinAprobado) if row.PrecioMinAprobado is not None else None,
        "precio_target": float(row.PrecioTarget) if row.PrecioTarget is not None else None,
        "creado_por": row.CreadoPor,
        "creado_en": row.CreadoEnUtc.isoformat(),
        "modificado_por": row.ModificadoPor,
        "modificado_en": row.ModificadoEnUtc.isoformat() if row.ModificadoEnUtc else None,
        "etag": _etag(row.RowVer),
        "aprobacion": _ultima_aprobacion(row),
    }
    if with_snapshot:
        data["snapshot"] = json.loads(row.SnapshotJson)
    return data


def _replace_piezas(cursor, cotizacion_id: int, piezas: list[dict]) -> None:
    cursor.execute("DELETE FROM dbo.App_Finanzas_Pricing_CotizacionPieza WHERE IdCotizacion = ?", cotizacion_id)
    for i, p in enumerate(piezas, start=1):
        cursor.execute(
            """
            INSERT INTO dbo.App_Finanzas_Pricing_CotizacionPieza
                (IdCotizacion, Linea, PartNo, Descripcion, Superficie, AnchoMm, AltoMm,
                 Piezas, Sets, FormulaCode, Color, Bb, Feat)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cotizacion_id, i, p.get("part_no"), p.get("descripcion"), p.get("superficie"),
            p.get("ancho_mm"), p.get("alto_mm"), p.get("piezas", 1), p.get("sets", 1),
            p.get("formula_code"), p.get("color"), p.get("bb"), p.get("feat"),
        )


def list_cotizaciones(*, estado: str | None, cliente: str | None,
                      limit: int, offset: int) -> list[dict]:
    query = f"""
        SELECT {_COT_COLS}, ap.*
        FROM dbo.App_Finanzas_Pricing_Cotizacion c
        {_ULTIMA_APROBACION}
        WHERE Eliminada = 0
          AND (? IS NULL OR Estado = ?)
          AND (? IS NULL OR Cliente LIKE ?)
        ORDER BY Fecha DESC, IdCotizacion DESC
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
    """
    like = f"%{cliente}%" if cliente else None
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(query, estado, estado, cliente, like, offset, limit)
        return [_cot_row(r) for r in cur.fetchall()]


def list_cotizaciones_de(claves: set[str], *, estado: str | None, cliente: str | None,
                         limit: int, offset: int) -> list[dict]:
    """Cotizaciones de un COMERCIAL: las de sus nombres (responsables.py). Se filtra en Python con la misma
    normalizacion que usa Config, y despues se pagina."""
    from app.services.responsables import filtrar  # import diferido: responsables no depende de la base

    if not claves:
        return []
    query = f"""
        SELECT {_COT_COLS}, ap.*
        FROM dbo.App_Finanzas_Pricing_Cotizacion c
        {_ULTIMA_APROBACION}
        WHERE Eliminada = 0 AND Pm IS NOT NULL
          AND (? IS NULL OR Estado = ?)
          AND (? IS NULL OR Cliente LIKE ?)
        ORDER BY Fecha DESC, IdCotizacion DESC
    """
    like = f"%{cliente}%" if cliente else None
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(query, estado, estado, cliente, like)
        suyas = filtrar([_cot_row(r) for r in cur.fetchall()], claves)
    return suyas[offset:offset + limit]


def pm_de(codigo: str) -> str | None:
    """Jefe de Proyecto (responsable) de una cotizacion. NotFound si no existe."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT Pm FROM dbo.App_Finanzas_Pricing_Cotizacion WHERE Codigo = ? AND Eliminada = 0", codigo)
        row = cur.fetchone()
        if not row:
            raise NotFound("Cotizacion no encontrada.")
        return row.Pm


def get_cotizacion(codigo: str) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT {_COT_COLS}, SnapshotJson, ap.* FROM dbo.App_Finanzas_Pricing_Cotizacion c "
            f"{_ULTIMA_APROBACION} WHERE Codigo = ? AND Eliminada = 0",
            codigo,
        )
        row = cur.fetchone()
        if not row:
            raise NotFound("Cotizacion no encontrada.")
        data = _cot_row(row, with_snapshot=True)
        cur.execute(
            """
            SELECT Linea, PartNo, Descripcion, Superficie, AnchoMm, AltoMm, Piezas, Sets,
                   FormulaCode, Color, Bb, Feat
            FROM dbo.App_Finanzas_Pricing_CotizacionPieza WHERE IdCotizacion = ? ORDER BY Linea
            """,
            row.IdCotizacion,
        )
        data["piezas"] = [
            {
                "linea": r.Linea, "part_no": r.PartNo, "descripcion": r.Descripcion,
                "superficie": r.Superficie,
                "ancho_mm": float(r.AnchoMm) if r.AnchoMm is not None else None,
                "alto_mm": float(r.AltoMm) if r.AltoMm is not None else None,
                "piezas": r.Piezas, "sets": r.Sets, "formula_code": r.FormulaCode,
                "color": r.Color, "bb": r.Bb, "feat": r.Feat,
            }
            for r in cur.fetchall()
        ]
        return data


def create_cotizacion(payload: dict, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        # El indice unico incluye las eliminadas (borrado logico): el codigo no se reutiliza.
        cur.execute("SELECT 1 FROM dbo.App_Finanzas_Pricing_Cotizacion WHERE Codigo = ?", payload["codigo"])
        if cur.fetchone():
            raise Conflict("Ya existe una cotizacion con ese codigo.")
        cur.execute(
            """
            INSERT INTO dbo.App_Finanzas_Pricing_Cotizacion
                (Codigo, Fecha, UnidadComercial, Cliente, Pm, Programa, Estado,
                 PrecioMinAprobado, PrecioTarget, SnapshotJson, CreadoPor)
            OUTPUT INSERTED.IdCotizacion
            VALUES (?, ?, ?, ?, ?, ?, 'abierta', ?, ?, ?, ?)
            """,
            payload["codigo"], payload["fecha"], payload.get("unidad_comercial"),
            payload.get("cliente"), payload.get("pm"), payload.get("programa"),
            payload.get("precio_min_aprobado"), payload.get("precio_target"),
            json.dumps(payload["snapshot"], ensure_ascii=False), user["email"],
        )
        cot_id = cur.fetchone()[0]
        _replace_piezas(cur, cot_id, payload.get("piezas", []))
        _write_audit(cur, user=user, evento="COTIZACION_CREADA", entidad="Cotizacion",
                     entidad_id=payload["codigo"], ip=ip)
        conn.commit()
    return get_cotizacion(payload["codigo"])


def update_cotizacion(codigo: str, payload: dict, etag: str, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Fecha = ?, UnidadComercial = ?, Cliente = ?, Pm = ?, Programa = ?,
                   PrecioMinAprobado = ?, PrecioTarget = ?, SnapshotJson = ?,
                   -- Editar una cotizacion aprobada la devuelve a abierta: requiere nueva aprobacion.
                   Estado = CASE WHEN Estado = 'aprobada' THEN 'abierta' ELSE Estado END,
                   ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
            OUTPUT INSERTED.IdCotizacion
             WHERE Codigo = ? AND Eliminada = 0 AND RowVer = ? AND Estado <> 'en_aprobacion'
            """,
            payload["fecha"], payload.get("unidad_comercial"), payload.get("cliente"),
            payload.get("pm"), payload.get("programa"), payload.get("precio_min_aprobado"),
            payload.get("precio_target"), json.dumps(payload["snapshot"], ensure_ascii=False),
            user["email"], codigo, _from_etag(etag),
        )
        row = cur.fetchone()
        if not row:
            cur.execute("SELECT Estado FROM dbo.App_Finanzas_Pricing_Cotizacion WHERE Codigo = ? AND Eliminada = 0", codigo)
            existing = cur.fetchone()
            if not existing:
                raise NotFound("Cotizacion no encontrada.")
            if existing.Estado == "en_aprobacion":
                raise Conflict("La cotizacion esta en aprobacion y no se puede editar.")
            raise Conflict("La cotizacion fue modificada por otra persona. Recarga y reintenta.")
        _replace_piezas(cur, row[0], payload.get("piezas", []))
        _write_audit(cur, user=user, evento="COTIZACION_ACTUALIZADA", entidad="Cotizacion",
                     entidad_id=codigo, ip=ip)
        conn.commit()
    return get_cotizacion(codigo)


def set_estado_cotizacion(codigo: str, estado: str, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Estado = ?, ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE Codigo = ? AND Eliminada = 0 AND Estado <> 'en_aprobacion'
            """,
            estado, user["email"], codigo,
        )
        if cur.rowcount == 0:
            cur.execute("SELECT Estado FROM dbo.App_Finanzas_Pricing_Cotizacion WHERE Codigo = ? AND Eliminada = 0", codigo)
            existing = cur.fetchone()
            if not existing:
                raise NotFound("Cotizacion no encontrada.")
            raise Conflict("La cotizacion esta en aprobacion: se aprueba, rechaza o cancela desde la solicitud.")
        _write_audit(cur, user=user, evento="COTIZACION_ESTADO", entidad="Cotizacion",
                     entidad_id=codigo, ip=ip, detalle={"estado": estado})
        conn.commit()
    return get_cotizacion(codigo)


def delete_cotizacion(codigo: str, *, user: dict, ip: str | None) -> None:
    """Borrado logico: la fila se conserva para auditoria."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Cotizacion
               SET Eliminada = 1, ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE Codigo = ? AND Eliminada = 0
            """,
            user["email"], codigo,
        )
        if cur.rowcount == 0:
            raise NotFound("Cotizacion no encontrada.")
        _write_audit(cur, user=user, evento="COTIZACION_ELIMINADA", entidad="Cotizacion",
                     entidad_id=codigo, ip=ip)
        conn.commit()


# ───────────────────────── Formulas ─────────────────────────
# Una formula se identifica por su VARIANTE: codigo + tono + clasificacion (TipoProd) + PVB-T, igual que en el
# Paso 2 del cotizador. Se direcciona por IdFormula. DetalleJson guarda la entrada completa del cotizador
# (valores exactos); las columnas son copias para buscar y reportar.

_FM_COLS = """
    IdFormula, Code, Tono, TipoProd, PvbT, Nombre, Nivel, Geo, Area, EspesorMm, RechPct,
    EmpqM2, PintM2, TecoM2, CostoTotal, CreadoPor, CreadoEnUtc, ModificadoPor,
    ModificadoEnUtc, RowVer
"""


def _num(v):
    return float(v) if v is not None else None


def _fm_row(row, with_detail: bool = False) -> dict[str, Any]:
    data = {
        "id": row.IdFormula, "code": row.Code, "tono": row.Tono, "tipo_prod": row.TipoProd,
        "pvb_t": bool(row.PvbT), "nombre": row.Nombre, "nivel": row.Nivel,
        "geo": row.Geo, "area": _num(row.Area),
        "espesor_mm": _num(row.EspesorMm), "rech_pct": _num(row.RechPct),
        "empq_m2": _num(row.EmpqM2), "pint_m2": _num(row.PintM2), "teco_m2": _num(row.TecoM2),
        "costo_total": _num(row.CostoTotal), "creado_por": row.CreadoPor,
        "creado_en": row.CreadoEnUtc.isoformat(), "modificado_por": row.ModificadoPor,
        "modificado_en": row.ModificadoEnUtc.isoformat() if row.ModificadoEnUtc else None,
        "etag": _etag(row.RowVer),
    }
    if with_detail:
        data["detalle"] = json.loads(row.DetalleJson)
    return data


def _fm_params(p: dict) -> tuple:
    return (
        p.get("nombre"), p.get("nivel"), p.get("geo"), p.get("area"),
        p.get("espesor_mm"), p.get("rech_pct"), p.get("empq_m2"), p.get("pint_m2"),
        p.get("teco_m2"), p.get("costo_total"), json.dumps(p["detalle"], ensure_ascii=False),
    )


def formula_key(p: dict) -> tuple[str, str, str, bool]:
    return ((p.get("code") or "").strip(), (p.get("tono") or "").strip(),
            (p.get("tipo_prod") or "").strip(), bool(p.get("pvb_t")))


def _key_text(key: tuple) -> str:
    code, tono, tipo, pvb = key
    return " · ".join(x for x in (code, tono, tipo, "PVB-T" if pvb else "") if x)


def list_formulas(*, q: str | None, limit: int, offset: int, with_detail: bool = False) -> list[dict]:
    like = f"%{q}%" if q else None
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT {_FM_COLS}{", DetalleJson" if with_detail else ""} FROM dbo.App_Finanzas_Pricing_Formula
            WHERE Eliminada = 0 AND (? IS NULL OR Code LIKE ? OR Nombre LIKE ? OR Tono LIKE ?)
            ORDER BY Code, Tono, TipoProd, PvbT, IdFormula
            OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
            """,
            q, like, like, like, offset, limit,
        )
        return [_fm_row(r, with_detail=with_detail) for r in cur.fetchall()]


def get_formula(formula_id: int) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT {_FM_COLS}, DetalleJson FROM dbo.App_Finanzas_Pricing_Formula WHERE IdFormula = ? AND Eliminada = 0",
            formula_id,
        )
        row = cur.fetchone()
        if not row:
            raise NotFound("Formula no encontrada.")
        return _fm_row(row, with_detail=True)


def find_formula_id(key: tuple[str, str, str, bool]) -> int | None:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT IdFormula FROM dbo.App_Finanzas_Pricing_Formula
               WHERE Code = ? AND Tono = ? AND TipoProd = ? AND PvbT = ? AND Eliminada = 0""",
            *key,
        )
        row = cur.fetchone()
        return row.IdFormula if row else None


def create_formula(payload: dict, *, user: dict, ip: str | None) -> dict:
    key = formula_key(payload)
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT 1 FROM dbo.App_Finanzas_Pricing_Formula WITH (UPDLOCK, HOLDLOCK)
               WHERE Code = ? AND Tono = ? AND TipoProd = ? AND PvbT = ? AND Eliminada = 0""",
            *key,
        )
        if cur.fetchone():
            raise Conflict(f"Ya existe la formula {_key_text(key)}.")
        try:
            cur.execute(
                """
                INSERT INTO dbo.App_Finanzas_Pricing_Formula
                    (Code, Tono, TipoProd, PvbT, Nombre, Nivel, Geo, Area, EspesorMm, RechPct,
                     EmpqM2, PintM2, TecoM2, CostoTotal, DetalleJson, CreadoPor)
                OUTPUT INSERTED.IdFormula
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                *key, *_fm_params(payload), user["email"],
            )
            new_id = cur.fetchone()[0]
        except pyodbc.IntegrityError:
            raise Conflict(f"Ya existe la formula {_key_text(key)}.")
        _write_audit(cur, user=user, evento="FORMULA_CREADA", entidad="Formula",
                     entidad_id=str(new_id), ip=ip,
                     detalle={"variante": _key_text(key), "costo_total": payload.get("costo_total")})
        conn.commit()
    return get_formula(new_id)


def update_formula(formula_id: int, payload: dict, etag: str, *, user: dict, ip: str | None) -> dict:
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT Code, Tono, TipoProd, PvbT, CostoTotal, DetalleJson, RowVer
               FROM dbo.App_Finanzas_Pricing_Formula WITH (UPDLOCK, HOLDLOCK)
               WHERE IdFormula = ? AND Eliminada = 0""",
            formula_id,
        )
        prev = cur.fetchone()
        if not prev:
            raise NotFound("Formula no encontrada.")
        if bytes(prev.RowVer) != _from_etag(etag):
            raise Conflict("La formula fue modificada por otra persona. Recarga y reintenta.")
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Formula
               SET Nombre = ?, Nivel = ?, Geo = ?, Area = ?, EspesorMm = ?,
                   RechPct = ?, EmpqM2 = ?, PintM2 = ?, TecoM2 = ?, CostoTotal = ?,
                   DetalleJson = ?, ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
             WHERE IdFormula = ? AND Eliminada = 0
            """,
            *_fm_params(payload), user["email"], formula_id,
        )
        key = (prev.Code, prev.Tono, prev.TipoProd, bool(prev.PvbT))
        # La version anterior completa queda en la auditoria: los costos de una formula no se pierden al editarla.
        _write_audit(cur, user=user, evento="FORMULA_ACTUALIZADA", entidad="Formula",
                     entidad_id=str(formula_id), ip=ip,
                     detalle={"variante": _key_text(key),
                              "costo_total_anterior": _num(prev.CostoTotal),
                              "costo_total_nuevo": payload.get("costo_total"),
                              "anterior": json.loads(prev.DetalleJson)})
        conn.commit()
    return get_formula(formula_id)


def delete_formula(formula_id: int, *, user: dict, ip: str | None) -> None:
    """Borrado logico (Eliminada = 1): la fila y su detalle se conservan."""
    with get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE dbo.App_Finanzas_Pricing_Formula
               SET Eliminada = 1, ModificadoPor = ?, ModificadoEnUtc = SYSUTCDATETIME()
            OUTPUT INSERTED.Code, INSERTED.Tono, INSERTED.TipoProd, INSERTED.PvbT
             WHERE IdFormula = ? AND Eliminada = 0
            """,
            user["email"], formula_id,
        )
        row = cur.fetchone()
        if not row:
            raise NotFound("Formula no encontrada.")
        _write_audit(cur, user=user, evento="FORMULA_ELIMINADA", entidad="Formula",
                     entidad_id=str(formula_id), ip=ip,
                     detalle={"variante": _key_text((row.Code, row.Tono, row.TipoProd, bool(row.PvbT)))})
        conn.commit()
