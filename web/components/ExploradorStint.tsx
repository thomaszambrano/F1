"use client";

import { useState } from "react";
import { COLOR, NOMBRE, conSigno, stint } from "@/lib/datos";

const AN = 760, AL = 300;
const M = { arriba: 16, derecha: 16, abajo: 38, izquierda: 56 };

/** Mínimos cuadrados sobre lo que quede a la vista. Con un solo stint, un intercepto y una
 *  pendiente es todo el modelo: Sxy/Sxx, la misma cuenta que hace la herramienta. */
function pendienteDe(puntos: { edad: number; tiempo: number }[]) {
  if (puntos.length < 3) return null;
  const n = puntos.length;
  const mx = puntos.reduce((a, p) => a + p.edad, 0) / n;
  const my = puntos.reduce((a, p) => a + p.tiempo, 0) / n;
  let sxx = 0, sxy = 0, syy = 0;
  for (const p of puntos) {
    sxx += (p.edad - mx) ** 2;
    sxy += (p.edad - mx) * (p.tiempo - my);
    syy += (p.tiempo - my) ** 2;
  }
  if (sxx <= 0 || n < 3) return null;
  const b = sxy / sxx;
  const sigma2 = Math.max(syy - (sxy * sxy) / sxx, 0) / (n - 2);
  return { b, se: Math.sqrt(sigma2 / sxx), mx, my, n };
}

export default function ExploradorStint() {
  const todas = stint.vueltas;
  const [desde, setDesde] = useState(0);
  const [hasta, setHasta] = useState(todas.length);

  const vistas = todas.slice(desde, hasta);
  const ajuste = pendienteDe(vistas);
  const completo = pendienteDe(todas)!;
  const color = COLOR[stint.compuesto];

  const xs = todas.map((p) => p.edad), ys = todas.map((p) => p.tiempo);
  const xMin = Math.min(...xs), xMax = Math.max(...xs);
  const relleno = (Math.max(...ys) - Math.min(...ys)) * 0.12;
  const yMin = Math.min(...ys) - relleno, yMax = Math.max(...ys) + relleno;
  const ex = (v: number) => M.izquierda + ((v - xMin) / (xMax - xMin || 1)) * (AN - M.izquierda - M.derecha);
  const ey = (v: number) => M.arriba + (1 - (v - yMin) / (yMax - yMin || 1)) * (AL - M.arriba - M.abajo);

  return (
    <figure className="grafico">
      <div className="controles" style={{ marginTop: 0 }}>
        <label htmlFor="desde" className="titulo-control">Drop first</label>
        <input id="desde" type="range" min={0} max={Math.max(0, hasta - 4)} value={desde}
          onChange={(e) => setDesde(Number(e.target.value))} style={{ width: 140 }} />
        <span className="mono">{desde}</span>
        <label htmlFor="hasta" className="titulo-control" style={{ marginLeft: "1rem" }}>Keep up to lap</label>
        <input id="hasta" type="range" min={desde + 4} max={todas.length} value={hasta}
          onChange={(e) => setHasta(Number(e.target.value))} style={{ width: 140 }} />
        <span className="mono">{hasta}</span>
        <button className="ficha" style={{ marginLeft: "auto" }}
          onClick={() => { setDesde(0); setHasta(todas.length); }}>Reset</button>
      </div>

      <svg viewBox={`0 0 ${AN} ${AL}`} role="img"
        aria-label={`Lap times of a single ${NOMBRE[stint.compuesto]} stint at ${stint.circuito} ${stint.year}`}>
        {Array.from({ length: 5 }, (_, i) => {
          const v = yMin + ((yMax - yMin) * i) / 4;
          return (
            <g key={i}>
              <line className="rejilla-linea" x1={M.izquierda} x2={AN - M.derecha} y1={ey(v)} y2={ey(v)} />
              <text className="texto-eje" x={M.izquierda - 8} y={ey(v) + 3.5} textAnchor="end">{v.toFixed(1)}</text>
            </g>
          );
        })}
        {Array.from({ length: 8 }, (_, i) => {
          const v = Math.round(xMin + ((xMax - xMin) * i) / 7);
          return <text key={i} className="texto-eje" x={ex(v)} y={AL - M.abajo + 16} textAnchor="middle">{v}</text>;
        })}

        <line x1={ex(xMin)} y1={ey(completo.my + completo.b * (xMin - completo.mx))}
          x2={ex(xMax)} y2={ey(completo.my + completo.b * (xMax - completo.mx))}
          stroke="#5b646f" strokeWidth={1.5} strokeDasharray="5 4" />
        {ajuste && (
          <line x1={ex(vistas[0].edad)} y1={ey(ajuste.my + ajuste.b * (vistas[0].edad - ajuste.mx))}
            x2={ex(vistas[vistas.length - 1].edad)}
            y2={ey(ajuste.my + ajuste.b * (vistas[vistas.length - 1].edad - ajuste.mx))}
            stroke={color} strokeWidth={2.5} />
        )}
        {todas.map((p, i) => {
          const dentro = i >= desde && i < hasta;
          return (
            <circle key={p.edad} cx={ex(p.edad)} cy={ey(p.tiempo)} r={dentro ? 3.4 : 2.4}
              fill={dentro ? color : "#39434e"} opacity={dentro ? 1 : 0.65}>
              <title>{`Age ${p.edad}: ${p.tiempo.toFixed(3)} s`}</title>
            </circle>
          );
        })}
        <text className="texto-eje" x={AN / 2} y={AL - 4} textAnchor="middle">Tyre age (laps)</text>
        <text className="texto-eje" x={-AL / 2} y={13} textAnchor="middle" transform="rotate(-90)">Lap time (s)</text>
      </svg>

      <div className="leyenda">
        <span><i style={{ background: color }} />
          Slope on the {vistas.length} laps shown:{" "}
          <strong className="mono" style={{ color: "#fff" }}>
            {ajuste ? `${conSigno(ajuste.b, 4)} ± ${ajuste.se.toFixed(4)}` : "too few laps"}
          </strong>
        </span>
        <span><i style={{ background: "#5b646f" }} />
          Whole stint: <span className="mono">{conSigno(completo.b, 4)} ± {completo.se.toFixed(4)}</span>
        </span>
      </div>

      <figcaption>
        One real stint: car {stint.piloto} on {NOMBRE[stint.compuesto]} tyres at {stint.circuito}{" "}
        {stint.year}, {todas.length} clean laps, the longest single stint in the whole data set.
        Drag the handles to drop laps from either end and watch the slope move. That is the whole
        problem in one chart — a number this easy to steer by choosing which laps count is a
        number you have to validate out of sample before you publish it, which is what the section
        above does.
      </figcaption>
    </figure>
  );
}
