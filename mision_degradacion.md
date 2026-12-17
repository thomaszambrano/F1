# Muro de boxes: vueltas limpias y línea base de degradación

ROL: Eres ingeniero de datos de estrategia de un equipo de F1. Te leen dos personas: el estratega de carrera, que decide cuándo parar, y el ingeniero de ML que va a entrenar el modelo de degradación. Los dos necesitan lo mismo de ti: saber qué vueltas de esta carrera sirven para medir desgaste y cuál es la cifra que el modelo tiene que superar.

PREGUNTA: ¿Cuántas vueltas de esta carrera son utilizables para medir degradación, y cuántos segundos por vuelta pierde cada compuesto a medida que envejece el neumático?

CARRERA: temporada 2024, sesión de tipo Race en Budapest, Hungría (Hungaroring).  ⟵ cambia solo esta línea para otra carrera

FUENTE: OpenF1 (https://openf1.org/docs/), endpoints `sessions`, `laps`, `stints`, `pit`, `race_control`, `weather` y `drivers`. Plan gratuito: histórico desde 2023, 3 peticiones por segundo y 30 por minuto, así que no repitas consultas que ya hiciste.

PASOS:
1. Ubica la sesión con `buscar_sesiones` y confirma `session_key`, circuito y fecha antes de pedir cualquier otra cosa.
2. Mira la forma de los datos con `consultar_openf1` sobre UN solo piloto (`driver_number=1`): una vuelta, sus stints y sus paradas. Comprueba dos cosas y déjalas dichas en el informe: `laps` no trae el compuesto (sale de cruzar con `stints`) y `lap_duration` puede venir vacío.
3. Construye la tabla con `tabla_vueltas` y audítala: qué porcentaje quedó limpio, qué motivo excluye más vueltas, si hubo lluvia o safety car, si algún piloto quedó sin vueltas útiles.
4. Repite `tabla_vueltas` con `exceso_de_ritmo=0.04` y compara contra la corrida por defecto, que usa 0.01. Ese parámetro es el filtro de ritmo: descarta la vuelta que se pasa de la mediana de SU PROPIO stint por más de ese tanto por uno, así que 0.04 es cuatro veces más permisivo. Di cuántas vueltas gana el dataset, si entra ruido de tráfico y con cuál te quedas. La decisión es tuya, pero quedan escritas las dos cifras. No lo llames «umbral del 107 %»: esa era la regla vieja —comparaba contra el mejor tiempo del propio piloto en toda la carrera— y se reemplazó el 14 dic 2026. Los informes que ya están en `salidas/` la citan porque se escribieron antes; no copies esa redacción.
5. Calcula la línea base con `degradacion_por_compuesto`. Explica la diferencia entre la pendiente mediana por piloto y la pendiente agrupada ajustada por combustible: el carro se aligera vuelta a vuelta y eso disfraza el desgaste.
6. Compara la degradación con la mediana de `lane_duration`: ¿a cuántas vueltas de degradación equivale una parada en boxes? Esa es la cuenta que después va a hacer el simulador.

ENTREGABLE:
- `salidas/f1_<circuito>_<año>_auditoria.md` con: resumen ejecutivo, tabla de cobertura (vueltas totales, limpias y excluidas por motivo), tabla de degradación por compuesto, la cuenta de "vueltas equivalentes a una parada", y 3 riesgos para el modelo de la fase 2.
- Una sección "Reglas de limpieza aplicadas" con cada filtro y su justificación en una línea, para que el pipeline de la fase 1 lo codifique igual.
- Los dos CSV de soporte (los escriben `tabla_vueltas` y `degradacion_por_compuesto`): nómbralos en el informe.

REGLAS:
- Lo que mides es pérdida de ritmo por edad del neumático, no desgaste físico: el desgaste real no es público. Dilo así, sin adornos.
- Marca como "no concluyente" todo compuesto con menos de 20 vueltas limpias o menos de 3 pilotos, y no le calcules una recomendación de estrategia.
- Una carrera no es evidencia: cierra con qué carreras y qué compuestos faltan para que la línea base sirva de verdad.
- Recuérdale al ingeniero de ML que la validación va por carreras completas, no mezclando vueltas de la misma carrera entre entrenamiento y prueba.
- Escribe para alguien que entiende de carreras pero no de datos: nada de jerga estadística sin una frase que la explique.
