# Proyecto F1 — Pit Wall de estrategia de carrera

> Estado: idea guardada (15 nov 2026). Arrancar cuando termine Project 12.

## La idea en una frase

Un sistema que reproduce el trabajo del muro de boxes de un equipo de F1: limpia datos reales de carreras, aprende cómo se degradan los neumáticos y cuánto cuesta parar, simula estrategias y recomienda cuándo parar y con qué compuesto, vuelta a vuelta.

## Por qué este proyecto

Los equipos de F1 contratan **ML engineers, data engineers y software engineers**, y casi todos esos roles existen para lo mismo: que el equipo tome mejores decisiones de estrategia. En vez de hacer tres modelos sueltos (desgaste, ritmo, combustible), el proyecto los conecta en una sola decisión, igual que en un equipo real.

Ofertas que inspiraron el proyecto (ver el análisis completo en el doc "Software engineering en F1: equipos y ofertas"):

| Equipo | Rol | Qué del proyecto lo cubre |
| --- | --- | --- |
| Red Bull | Software Engineer – Technology & Analysis Tools (estrategia, telemetría) | Simulador, API, dashboard |
| Williams | Race Strategy Data Engineer – Live Analytics | Pipeline de datos, modo repetición |
| Williams | Graduate AI Machine Learning Engineer (Python, PyTorch, Polars) | Modelos de la fase 2 |
| Racing Bulls | Industrial Placement: Software, Data Science, Race Strategy (patrocina visa UK) | Todo el proyecto |
| Aston Martin | Graduate Data Scientist – Vehicle Science (pandas, scikit-learn) | Modelos y validación |
| Alpine / McLaren | Software Engineer (C#/.NET) | Extra: API en C#/.NET |
| Cadillac | Aerodynamics AI Placement (LLMs, RAG) | Extra: agente ingeniero de carrera |

## Qué datos existen de verdad

Fuente principal: **OpenF1** (https://openf1.org/docs/), API comunitaria.

- Gratis: solo datos históricos (desde 2023), uso personal, 3 peticiones/segundo y 30/minuto.
- En vivo: plan sponsor de €9.90/mes (no hace falta para este proyecto).
- Endpoints útiles: `laps` (tiempo por vuelta, sectores, `is_pit_out_lap`), `stints` (compuesto, `tyre_age_at_start`, vuelta inicio/fin), `pit` (`lane_duration`, `stop_duration`), `weather` (temperatura de pista, lluvia), `intervals` (gap al de adelante), `race_control` (banderas, safety car), `position`, `team_radio`, `car_data` (velocidad, acelerador, freno a ~3.7 Hz).

Fuente secundaria: **FastF1** (librería Python). Ojo: la mayoría de funciones ahora piden suscripción F1TV Access.

**Lo que NO es público:** el desgaste físico del neumático y el consumo de combustible.

- Desgaste → se infiere como **pérdida de ritmo por vuelta de edad del neumático**. Es lo mismo que hacen los ingenieros de estrategia en carrera.
- Combustible → el carro se aligera vuelta a vuelta; el modelo aprende ese efecto usando **vueltas restantes** como proxy.

## Arquitectura general

```
OpenF1 API
   │  (carga incremental, caché, reintentos)
   ▼
[Fase 1] Data lake (Parquet crudo) → limpieza → tabla de "vueltas limpias"
   │
   ▼
[Fase 2] Modelos: ritmo/degradación · pérdida en boxes · probabilidad de safety car
   │
   ▼
[Fase 3] Simulador Monte Carlo de estrategias → API
   │
   ▼
[Fase 4] Dashboard React + TypeScript con modo repetición
   │
[Fase 5] Extras: API en C#/.NET · agente "ingeniero de carrera" · radios con voz · despliegue en AWS
```

## Fases

| Fase | Disciplina principal | Entregable | Archivo |
| --- | --- | --- | --- |
| 1 | Data engineering | Pipeline + tabla de vueltas limpias de una temporada | `fases/fase-1-data-engineering.md` |
| 2 | ML engineering | Modelo de degradación validado en carreras no vistas | `fases/fase-2-modelos-ml.md` |
| 3 | Software engineering | Simulador de estrategia + API | `fases/fase-3-simulador-y-api.md` |
| 4 | Software engineering (front) | Dashboard con modo repetición | `fases/fase-4-dashboard-replay.md` |
| 5 | Todas | C#/.NET, agente, voz, cloud | `fases/fase-5-extras.md` |

## Hitos de contenido

- Al terminar la **fase 2**: artículo en Medium sobre curvas de degradación por compuesto (encaja con la estrategia de comunidad GDG / Google Cloud Medium).
- Al terminar la **fase 4**: post en LinkedIn con video del modo repetición de una carrera real.

## Diferenciador para entrevistas

- Validar siempre **prediciendo carreras que el modelo nunca vio** (no mezclar vueltas de la misma carrera entre train y test).
- 2026 trajo un **reglamento técnico nuevo**: un modelo entrenado con 2023-2025 probablemente se degrade con los carros de 2026. Medir y documentar ese cambio de distribución.
