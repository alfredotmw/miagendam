from fastapi import FastAPI
from database import Base, engine
from routers import user, agendas, turnos, pacientes, exports, practicas, obras_sociales
from init_data import init_data, sync_new_practicas, sync_quimio_practices  # 👉 AGREGADO

from migration_utils import check_and_migrate_db # 👉 MIGRACIÓN
import models  # 👉 AGREGADO para registrar tablas
import models.plantilla # Register P2 Model
import models.patologia # Register Patologia Model
import models.informe_clinico # Register InformeClinico Model

# Crear tablas en la base de datos (Moved to startup)
# Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Agenda Médica CMCNE",
    version="1.0.0",
    description="Sistema de gestión de turnos y agendas médicas para el Centro Oncológico Corrientes",
)

@app.get("/health")
def health_check():
    return {"status": "ok", "version": "v_export_fix_2.0"}

from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 👉 MIDDLEWARE PARA EVITAR CACHÉ EN ARCHIVOS ESTÁTICOS
from fastapi import Request
@app.middleware("http")
async def add_cache_control_header(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# 👉 Cambios de obra social programados: el primer uso de cada día aplica los que empiezan a regir
@app.middleware("http")
async def aplicar_coberturas_del_dia(request: Request, call_next):
    if not request.url.path.startswith(("/static", "/health")):
        from fastapi.concurrency import run_in_threadpool
        from services.coberturas import revisar_dia
        await run_in_threadpool(revisar_dia)
    return await call_next(request)

from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="static"), name="static")

# 👉 SE EJECUTA AUTOMÁTICAMENTE AL ARRANCAR FastAPI
@app.on_event("startup")
def startup_event():
    print("STARTING APP - FLUSHING LOGS")
    try:
        # Create Tables first!
        from database import Base, engine
        Base.metadata.create_all(bind=engine) 
        from migration_utils import check_and_migrate_db
        check_and_migrate_db(engine) # 👈 FORCE MIGRATION CHECK
    except Exception as e:
        print(f"[MIGRATION/DB ERROR]: {e}")

    try:
        init_data()
        from apply_agenda_permissions import apply_permissions
        apply_permissions()
        
    except Exception as e:
        print(f"[INIT DATA ERROR]: {e}")


# Registrar routers
from routers import user, agendas, turnos, pacientes, exports, practicas, obras_sociales, analytics, whatsapp, medicos, historia_clinica, debug_ops, backup, plantilla, radioterapia, common, uploads

app.include_router(user.router)
app.include_router(agendas.router)
app.include_router(turnos.router)
app.include_router(pacientes.router)
app.include_router(exports.router)
app.include_router(practicas.router)
app.include_router(obras_sociales.router)
app.include_router(analytics.router)
# from routers import statistics 
# app.include_router(statistics.router)
app.include_router(whatsapp.router)
app.include_router(medicos.router)
app.include_router(historia_clinica.router)
app.include_router(debug_ops.router)
from routers import backup
app.include_router(backup.router)

from routers import plantilla
app.include_router(plantilla.router)

from routers import radioterapia
app.include_router(radioterapia.router)

from routers import common
app.include_router(common.router)

from routers import informe_clinico
app.include_router(informe_clinico.router)

# Link al estudio en Visual Médica: módulo aislado. Si fallara al importar,
# la app arranca igual y solo queda sin esta función.
try:
    from routers import estudio_links
    app.include_router(estudio_links.router)
except Exception as e:
    print(f"[LINK ESTUDIO DESHABILITADO]: {e}")

# Estudios sin informe: módulo aislado y de solo lectura (únicamente SELECT).
try:
    from routers import estudios_sin_informe
    app.include_router(estudios_sin_informe.router)
except Exception as e:
    print(f"[ESTUDIOS SIN INFORME DESHABILITADO]: {e}")

# Feriados y plan de sesiones de radioterapia: módulo aislado.
try:
    from routers import feriados
    app.include_router(feriados.router)
except Exception as e:
    print(f"[FERIADOS DESHABILITADO]: {e}")

# Autorización de la obra social al dar el turno: módulo aislado (tabla propia).
try:
    from routers import autorizaciones
    app.include_router(autorizaciones.router)
except Exception as e:
    print(f"[AUTORIZACIONES DESHABILITADO]: {e}")

from fastapi.responses import RedirectResponse

@app.get("/")
def home():
    return RedirectResponse(url="/static/login.html")

from fastapi import Request
from fastapi.responses import JSONResponse

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    return JSONResponse(
        status_code=500,
        content={"detail": f"Global Error: {str(exc)}", "traceback": traceback.format_exc()},
    )




