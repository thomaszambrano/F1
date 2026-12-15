"use client";

import { useState } from "react";
import { paradas } from "@/lib/datos";

export default function CalculadoraParada() {
  const [circuito, setCircuito] = useState(paradas.por_circuito[0].circuito);
  const [ganancia, setGanancia] = useState(paradas.trafico.normal.a_pista_libre.ganancia_por_vuelta);

  const elegido = paradas.por_circuito.find((c) => c.circuito === circuito)!;
  const vueltas = elegido.mediana / ganancia;
  const libre = paradas.trafico.normal.a_pista_libre.ganancia_por_vuelta;
  const trafico = paradas.trafico.normal.en_trafico.ganancia_por_vuelta;

  return (
    <div className="tarjeta">
      <h3>When does a stop pay for itself?</h3>
      <p style={{ marginBottom: "1rem" }}>
        A stop buys fresh tyres and costs track position. Divide what it costs by what the new
        set gains per lap and you get the number of laps you need to still be racing for it to
        have been worth it.
      </p>

      <div className="controles" style={{ marginTop: 0 }}>
        <label htmlFor="circuito" className="titulo-control">Circuit</label>
        <select id="circuito" value={circuito} onChange={(e) => setCircuito(e.target.value)}>
          {[...paradas.por_circuito]
            .sort((a, b) => a.circuito.localeCompare(b.circuito))
            .map((c) => (
              <option key={c.circuito} value={c.circuito}>
                {c.circuito} — {c.mediana.toFixed(2)} s
              </option>
            ))}
        </select>
      </div>

      <div className="controles">
        <label htmlFor="ganancia" className="titulo-control">Gain per lap</label>
        <input id="ganancia" type="range" min={0.4} max={2.2} step={0.01} value={ganancia}
          onChange={(e) => setGanancia(Number(e.target.value))} />
        <span className="mono">{ganancia.toFixed(2)} s/lap</span>
      </div>
      <div className="controles" style={{ marginTop: ".25rem" }}>
        <button className="ficha" aria-pressed={ganancia === libre} onClick={() => setGanancia(libre)}>
          Measured, free air · {libre.toFixed(2)}
        </button>
        <button className="ficha" aria-pressed={ganancia === trafico} onClick={() => setGanancia(trafico)}>
          Measured, in traffic · {trafico.toFixed(2)}
        </button>
      </div>

      <p style={{ margin: "1.1rem 0 .25rem", color: "var(--texto)" }}>
        <span className="grande" style={{ color: "#fff" }}>{vueltas.toFixed(1)} laps</span>
      </p>
      <p style={{ marginBottom: 0 }}>
        {elegido.mediana.toFixed(2)} s ÷ {ganancia.toFixed(2)} s per lap, from{" "}
        {elegido.paradas} measured stops at {elegido.circuito}. Across all{" "}
        {paradas.en_carrera_normal} green-flag stops the measured median is{" "}
        <strong style={{ color: "#fff" }}>{paradas.amortizacion.vueltas} laps</strong> —{" "}
        {paradas.amortizacion.a_pista_libre} into free air, {paradas.amortizacion.en_trafico} into
        traffic.
      </p>
    </div>
  );
}
