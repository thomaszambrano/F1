"use client";

import { useState } from "react";
import { COLOR, NOMBRE, conSigno, degradacion, miles, type Compuesto } from "@/lib/datos";

const COMPUESTOS: Compuesto[] = ["SOFT", "MEDIUM", "HARD", "INTERMEDIATE"];
const AN = 760, AL = 330;
const M = { arriba: 18, derecha: 16, abajo: 38, izquierda: 52 };

export default function CurvaDegradacion() {
  const [compuesto, setCompuesto] = useState<Compuesto>("HARD");
  const [sobre, setSobre] = useState<number | null>(null);

  const bloque = degradacion.por_compuesto[compuesto];
  const curva = bloque.curva;
  const color = COLOR[compuesto];

  const edades = curva.map((p) => p.edad);
  const deltas = curva.map((p) => p.delta);
  const xMin = Math.min(...edades), xMax = Math.max(...edades);
  const relleno = (Math.max(...deltas) - Math.min(...deltas)) * 0.15 || 0.1;
  const yMin = Math.min(...deltas) - relleno, yMax = Math.max(...deltas) + relleno;

  const ex = (v: number) => M.izquierda + ((v - xMin) / (xMax - xMin || 1)) * (AN - M.izquierda - M.derecha);
  const ey = (v: number) => M.arriba + (1 - (v - yMin) / (yMax - yMin || 1)) * (AL - M.arriba - M.abajo);

  const linea = curva.map((p, i) => `${i ? "L" : "M"}${ex(p.edad).toFixed(1)},${ey(p.delta).toFixed(1)}`).join(" ");
  const pendiente = bloque.total?.pendiente_neta ?? 0;
  // La recta ajustada pasa por el centro de masa de la nube, no por el origen: lo que se
  // compara es su inclinación contra la de la curva, no su altura.
  const xMedio = (xMin + xMax) / 2;
  const yMedio = deltas.reduce((a, b) => a + b, 0) / deltas.length;
  const ajusteY = (x: number) => yMedio + pendiente * (x - xMedio);

  const marcasY = 5, marcasX = Math.min(8, xMax - xMin + 1);
  const punto = sobre !== null ? curva[sobre] : null;

  return (
    <figure className="grafico" style={{ margin: "1.25rem 0 0" }}>
      <div className="controles" style={{ marginTop: 0 }}>
        <span className="titulo-control">Compound</span>
        {COMPUESTOS.map((c) => (
          <button
            key={c}
            className="ficha"
            data-compuesto={c}
            aria-pressed={c === compuesto}
            onClick={() => { setCompuesto(c); setSobre(null); }}
          >
            {NOMBRE[c]}
          </button>
        ))}
      </div>

      <svg viewBox={`0 0 ${AN} ${AL}`} role="img"
        aria-label={`Lap time relative to the stint average, by tyre age, on the ${NOMBRE[compuesto]} compound`}>
        {Array.from({ length: marcasY }, (_, i) => {
          const v = yMin + ((yMax - yMin) * i) / (marcasY - 1);
          return (
            <g key={i}>
              <line className="rejilla-linea" x1={M.izquierda} x2={AN - M.derecha} y1={ey(v)} y2={ey(v)} />
              <text className="texto-eje" x={M.izquierda - 8} y={ey(v) + 3.5} textAnchor="end">
                {v >= 0 ? "+" : "−"}{Math.abs(v).toFixed(2)}
              </text>
            </g>
          );
        })}
        {Array.from({ length: marcasX }, (_, i) => {
          const v = Math.round(xMin + ((xMax - xMin) * i) / (marcasX - 1));
          return (
            <text key={i} className="texto-eje" x={ex(v)} y={AL - M.abajo + 16} textAnchor="middle">{v}</text>
          );
        })}
        {yMin < 0 && yMax > 0 && (
          <line className="eje" x1={M.izquierda} x2={AN - M.derecha} y1={ey(0)} y2={ey(0)} strokeDasharray="3 3" />
        )}

        <line x1={ex(xMin)} y1={ey(ajusteY(xMin))} x2={ex(xMax)} y2={ey(ajusteY(xMax))}
          stroke="#7d8793" strokeWidth={1.5} strokeDasharray="6 4" />
        <path d={linea} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" />

        {curva.map((p, i) => (
          <circle key={p.edad} cx={ex(p.edad)} cy={ey(p.delta)} r={sobre === i ? 5 : 3}
            fill={sobre === i ? "#fff" : color} stroke={color} strokeWidth={1.5}
            tabIndex={0} style={{ cursor: "pointer" }}
            onMouseEnter={() => setSobre(i)} onMouseLeave={() => setSobre(null)}
            onFocus={() => setSobre(i)} onBlur={() => setSobre(null)}>
            <title>{`Age ${p.edad}: ${conSigno(p.delta, 3)} s on ${miles(p.vueltas)} laps`}</title>
          </circle>
        ))}

        <text className="texto-eje" x={AN / 2} y={AL - 4} textAnchor="middle">Tyre age (laps)</text>
        <text className="texto-eje" x={-AL / 2} y={13} textAnchor="middle" transform="rotate(-90)">
          Seconds vs stint average
        </text>
      </svg>

      <div className="leyenda">
        <span><i style={{ background: color }} />Measured curve, centred inside each stint</span>
        <span><i style={{ background: "#7d8793" }} />Fitted net slope {conSigno(pendiente)} s/lap</span>
        <span style={{ marginLeft: "auto", fontFamily: "var(--mono)", color: punto ? "#fff" : undefined }}>
          {punto
            ? `age ${punto.edad} · ${conSigno(punto.delta, 3)} s · ${miles(punto.vueltas)} laps`
            : "hover a point"}
        </span>
      </div>

      <figcaption>
        Every lap is compared with the average of <em>its own stint</em>, so a lap at Monaco is
        never weighed against one at Monza. On {NOMBRE[compuesto]} this uses{" "}
        {miles(bloque.total?.vueltas ?? 0)} clean laps across {bloque.total?.stints ?? 0} stints
        and {bloque.total?.carreras ?? 0} races. The dashed line is the single number the model
        actually fits; the coloured line is what the laps do. They disagree, and the disagreement
        is the point: one slope does not describe a tyre.
      </figcaption>
    </figure>
  );
}
