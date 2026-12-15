"use client";

import { useState } from "react";
import { miles, temporadas } from "@/lib/datos";

const MOTIVO: Record<string, string> = {
  limpia: "Usable",
  lenta_para_su_stint: "Slower than its own stint by more than 1 %",
  salida_de_pits: "Out-lap",
  entrada_a_pits: "In-lap",
  neutralizada_sc_o_bandera: "Safety car or flag",
  vuelta_1_arrancada_parada: "Lap 1, standing start",
  sin_compuesto_en_stints: "No compound on record",
  sin_tiempo: "No lap time published",
};

export default function Cobertura() {
  const [year, setYear] = useState(temporadas.por_temporada[0].year);
  const temporada = temporadas.por_temporada.find((t) => t.year === year)!;
  const motivos = Object.entries(temporadas.motivos).sort((a, b) => b[1] - a[1]);

  return (
    <>
      <div className="rejilla dos">
        <div className="tarjeta">
          <h3>Why a lap gets thrown out</h3>
          <p style={{ marginBottom: ".9rem" }}>
            All {miles(temporadas.vueltas)} race laps, by what happened to them. Nothing is
            deleted: every excluded lap stays in the CSV with the reason it was excluded.
          </p>
          {motivos.map(([clave, n]) => (
            <div key={clave} style={{ marginBottom: ".5rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", gap: "1rem", fontSize: ".84rem" }}>
                <span>{MOTIVO[clave] ?? clave}</span>
                <span className="mono" style={{ color: "var(--tenue)" }}>
                  {miles(n)} · {((100 * n) / temporadas.vueltas).toFixed(1)}%
                </span>
              </div>
              <span className="barra-dato" style={{
                width: `${(n / temporadas.vueltas) * 100}%`,
                background: clave === "limpia" ? "var(--intermedio)" : "#4a5663",
              }} />
            </div>
          ))}
        </div>

        <div className="tarjeta">
          <h3>Season by season</h3>
          <p style={{ marginBottom: ".75rem" }}>
            2026 is the thinnest year: a wetter calendar leaves fewer laps that can be compared
            with each other.
          </p>
          <div className="tabla-marco" style={{ margin: 0 }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">Season</th>
                  <th scope="col" className="num">Races</th>
                  <th scope="col" className="num">Laps</th>
                  <th scope="col" className="num">Usable</th>
                </tr>
              </thead>
              <tbody>
                {temporadas.por_temporada.map((t) => (
                  <tr key={t.year}>
                    <th scope="row">{t.year}</th>
                    <td className="num">{t.carreras}</td>
                    <td className="num">{miles(t.vueltas)}</td>
                    <td className="num">
                      {miles(t.limpias)}{" "}
                      <span style={{ color: "var(--tenue)" }}>{t.porcentaje_limpias}%</span>
                    </td>
                  </tr>
                ))}
                <tr>
                  <th scope="row" style={{ fontWeight: 700 }}>All</th>
                  <td className="num">{temporadas.carreras}</td>
                  <td className="num">{miles(temporadas.vueltas)}</td>
                  <td className="num">
                    {miles(temporadas.limpias)}{" "}
                    <span style={{ color: "var(--tenue)" }}>{temporadas.porcentaje_limpias}%</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="controles">
        <span className="titulo-control">Every race</span>
        {temporadas.por_temporada.map((t) => (
          <button key={t.year} className="ficha" aria-pressed={t.year === year}
            onClick={() => setYear(t.year)}>{t.year}</button>
        ))}
      </div>

      <div className="tabla-marco" style={{ maxHeight: 360, overflowY: "auto" }}>
        <table>
          <thead>
            <tr>
              <th scope="col">Circuit</th>
              <th scope="col">Date</th>
              <th scope="col" className="num">Laps</th>
              <th scope="col" className="num">Usable</th>
              <th scope="col" className="num">%</th>
              <th scope="col" className="num">Stops</th>
              <th scope="col">Rain</th>
            </tr>
          </thead>
          <tbody>
            {temporada.carreras_detalle.map((c) => (
              <tr key={`${c.circuito}-${c.fecha}`}>
                <th scope="row">{c.circuito}</th>
                <td style={{ textAlign: "left", color: "var(--tenue)" }}>{c.fecha.slice(0, 10)}</td>
                <td className="num">{miles(c.vueltas)}</td>
                <td className="num">{miles(c.limpias)}</td>
                <td
                  className="num"
                  style={{ color: c.porcentaje < 60 ? "var(--acento)" : undefined }}
                  title={
                    c.limpias === 0
                      ? `No usable lap survived: ${miles(c.neutralizadas)} of ${miles(c.vueltas)} laps were run under a safety car or a flag.`
                      : undefined
                  }
                >
                  {c.porcentaje.toFixed(1)}{c.limpias === 0 ? " *" : ""}
                </td>
                <td className="num">{c.paradas}</td>
                <td style={{ textAlign: "left" }}>{c.lluvia ? "yes" : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {temporada.carreras_detalle.some((c) => c.limpias === 0) && (
        <p style={{ color: "var(--tenue)", fontSize: ".85rem" }}>
          * No lap of that race is usable: nearly all of them ran behind a safety car or under a
          flag. The laps are still in the CSV, each with the reason it was set aside.
        </p>
      )}
    </>
  );
}
