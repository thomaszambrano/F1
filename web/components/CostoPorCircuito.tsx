"use client";

import { useState } from "react";
import { paradas } from "@/lib/datos";

type Orden = "costo" | "paradas" | "nombre";

export default function CostoPorCircuito() {
  const [orden, setOrden] = useState<Orden>("costo");
  const filas = [...paradas.por_circuito].sort((a, b) =>
    orden === "costo" ? b.mediana - a.mediana
      : orden === "paradas" ? b.paradas - a.paradas
        : a.circuito.localeCompare(b.circuito));
  const tope = Math.max(...filas.map((f) => f.mediana));

  return (
    <figure className="grafico">
      <div className="controles" style={{ marginTop: 0 }}>
        <span className="titulo-control">Sort by</span>
        {([["costo", "Cost"], ["paradas", "Stops measured"], ["nombre", "Name"]] as [Orden, string][]).map(
          ([clave, texto]) => (
            <button key={clave} className="ficha" aria-pressed={orden === clave}
              onClick={() => setOrden(clave)}>{texto}</button>
          ))}
      </div>

      <table>
        <caption className="texto-eje" style={{ padding: ".4rem 0 .8rem", textAlign: "left", captionSide: "top" }}>
          Median net cost of a green-flag pit stop, in seconds. Circuits with at least 10 measured
          stops.
        </caption>
        <thead className="texto-eje" style={{ position: "static" }}>
          <tr>
            <th scope="col" style={{ background: "none", border: 0 }}>Circuit</th>
            <th scope="col" className="num" style={{ background: "none", border: 0 }}>Seconds</th>
            <th scope="col" style={{ background: "none", border: 0, width: "52%" }} />
            <th scope="col" className="num" style={{ background: "none", border: 0 }}>Stops</th>
          </tr>
        </thead>
        <tbody>
          {filas.map((f) => (
            <tr key={f.circuito}>
              <th scope="row" style={{ border: 0, fontWeight: 400 }}>{f.circuito}</th>
              <td className="num" style={{ border: 0 }}>{f.mediana.toFixed(2)}</td>
              <td style={{ border: 0 }}>
                <span className="barra-dato" style={{
                  width: `${(f.mediana / tope) * 100}%`,
                  background: `linear-gradient(90deg,#4a5663,${f.mediana === tope ? "var(--acento)" : "#6b7785"})`,
                }} />
              </td>
              <td className="num" style={{ border: 0, color: "var(--tenue)" }}>{f.paradas}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <figcaption>
        Measured against the driver&rsquo;s own pace in the same stint, not against the pit-lane
        clock. The median gap between the two is only{" "}
        {paradas.diferencia_con_lane_duration.toFixed(2)} s — which is exactly why the pit-lane
        time looks trustworthy and is not: per circuit it is off by up to eight seconds, and an
        undercut is decided on two.
      </figcaption>
    </figure>
  );
}
