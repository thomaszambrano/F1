"use client";

import { useMemo, useState } from "react";
import { COLOR, NOMBRE, conSigno, validacion, type Compuesto } from "@/lib/datos";

const MODELOS = [
  ["sin_degradacion", "No degradation", "Assume the tyre does not lose pace at all."],
  ["calendario", "Calendar average", "One pooled slope from every other race."],
  ["circuito", "Circuit history", "The slope of the other editions of this same circuit."],
  ["encogido", "Shrunk circuit", "Circuit history pulled toward the calendar average."],
] as const;

const ETIQUETA_GANADOR: Record<string, string> = {
  sin_degradacion: "No degradation",
  calendario: "Calendar",
  circuito: "Circuit",
  circuito_encogido: "Shrunk circuit",
};

export default function TablaValidacion() {
  const [compuesto, setCompuesto] = useState<Compuesto>("HARD");
  const presentes = validacion.por_compuesto.map((c) => c.compuesto);

  const detalle = useMemo(
    () =>
      validacion.detalle
        .filter((f) => f.compuesto === compuesto)
        .sort((a, b) => a.circuito.localeCompare(b.circuito) || a.year - b.year),
    [compuesto],
  );

  const total = Object.values(validacion.ganadores).reduce((a, b) => a + b, 0);

  return (
    <>
      <div className="tabla-marco">
        <table>
          <caption className="texto-eje" style={{ padding: ".6rem .85rem", textAlign: "left", captionSide: "top" }}>
            Median error of the predicted slope, in seconds per lap. Lower is better; the best
            model in each row is marked.
          </caption>
          <thead>
            <tr>
              <th scope="col">Compound</th>
              <th scope="col" className="num">Races</th>
              {MODELOS.map(([clave, nombre, ayuda]) => (
                <th key={clave} scope="col" className="num" title={ayuda}>{nombre}</th>
              ))}
              <th scope="col" className="num" title="How much two halves of the same race disagree: no model can beat this.">
                Noise floor
              </th>
            </tr>
          </thead>
          <tbody>
            {validacion.por_compuesto.map((c) => {
              const mejor = Math.min(...MODELOS.map(([k]) => c.errores[k]));
              return (
                <tr key={c.compuesto}>
                  <th scope="row" style={{ fontWeight: 600 }}>
                    <span aria-hidden style={{
                      display: "inline-block", width: 9, height: 9, borderRadius: 2,
                      background: COLOR[c.compuesto], marginRight: ".5rem",
                    }} />
                    {NOMBRE[c.compuesto]}
                  </th>
                  <td className="num">{c.carreras}</td>
                  {MODELOS.map(([k]) => (
                    <td key={k} className={`num${c.errores[k] === mejor ? " mejor" : ""}`}>
                      {c.errores[k].toFixed(4)}
                    </td>
                  ))}
                  <td className="num" style={{ color: "var(--tenue)" }}>{c.piso_de_ruido.toFixed(4)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="rejilla dos">
        <div className="tarjeta">
          <h3>Which model won each race</h3>
          <p style={{ marginBottom: ".9rem" }}>
            Across all {total} race–compound rows. A near-even split between four models is the
            portrait of four models that cannot be told apart.
          </p>
          {Object.entries(validacion.ganadores)
            .sort((a, b) => b[1] - a[1])
            .map(([clave, n]) => (
              <div key={clave} style={{ marginBottom: ".55rem" }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: ".85rem" }}>
                  <span>{ETIQUETA_GANADOR[clave] ?? clave}</span>
                  <span className="mono">{n}</span>
                </div>
                <span className="barra-dato" style={{
                  width: `${(n / total) * 100}%`,
                  background: clave === "circuito" ? "var(--acento)" : "#4a5663",
                }} />
              </div>
            ))}
        </div>

        <div className="tarjeta">
          <h3>Sign tests</h3>
          <p style={{ marginBottom: ".9rem" }}>
            How often each model beat the one below it, race by race. A two-sided p-value of 1.0
            means it won in fewer than half the races.
          </p>
          <div className="tabla-marco" style={{ margin: 0 }}>
            <table>
              <thead>
                <tr>
                  <th scope="col">Compound</th>
                  <th scope="col" className="num">Calendar &gt; nothing</th>
                  <th scope="col" className="num">Circuit &gt; calendar</th>
                </tr>
              </thead>
              <tbody>
                {validacion.por_compuesto.map((c) => (
                  <tr key={c.compuesto}>
                    <th scope="row">{NOMBRE[c.compuesto]}</th>
                    <td className="num">
                      {c.calendario_vs_nada.gana}/{c.calendario_vs_nada.de}
                      <span style={{ color: "var(--tenue)" }}> p={c.calendario_vs_nada.p?.toFixed(3)}</span>
                    </td>
                    <td className="num">
                      {c.circuito_vs_calendario.gana}/{c.circuito_vs_calendario.de}
                      <span style={{ color: "var(--tenue)" }}> p={c.circuito_vs_calendario.p?.toFixed(3)}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="controles">
        <span className="titulo-control">Race by race</span>
        {presentes.map((c) => (
          <button key={c} className="ficha" data-compuesto={c}
            aria-pressed={c === compuesto} onClick={() => setCompuesto(c)}>
            {NOMBRE[c]}
          </button>
        ))}
      </div>

      <div className="tabla-marco" style={{ maxHeight: 380, overflowY: "auto" }}>
        <table>
          <thead>
            <tr>
              <th scope="col">Circuit</th>
              <th scope="col" className="num">Year</th>
              <th scope="col" className="num" title="The net slope this race actually produced.">Observed</th>
              <th scope="col" className="num" title="Predicted from every other race.">Calendar</th>
              <th scope="col" className="num" title="Predicted from other editions of this circuit.">Circuit</th>
              <th scope="col">Winner</th>
            </tr>
          </thead>
          <tbody>
            {detalle.map((f) => (
              <tr key={`${f.circuito}-${f.year}`}>
                <th scope="row">{f.circuito}</th>
                <td className="num">{f.year}</td>
                <td className="num">{f.pendiente_observada === null ? "—" : conSigno(f.pendiente_observada)}</td>
                <td className="num">{f.pendiente_calendario === null ? "—" : conSigno(f.pendiente_calendario)}</td>
                <td className="num">
                  {f.pendiente_circuito === null
                    ? <span style={{ color: "var(--tenue)" }} title="No other edition of this circuit to learn from.">no edition</span>
                    : conSigno(f.pendiente_circuito)}
                </td>
                <td style={{ textAlign: "left", color: f.ganador === "circuito" ? "#fff" : "var(--tenue)" }}>
                  {ETIQUETA_GANADOR[f.ganador] ?? f.ganador}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figcaption>
        {validacion.sin_otra_edicion} of the {validacion.filas} rows have no other edition of the
        same circuit in the data, so &ldquo;circuit history&rdquo; has nothing to say about them.
        Those rows are excluded from the circuit-vs-calendar sign test rather than quietly scored
        against a fallback.
      </figcaption>
    </>
  );
}
