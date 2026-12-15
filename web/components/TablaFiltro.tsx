import { NOMBRE, TITULO_FILTRO, filtro, miles } from "@/lib/datos";

export default function TablaFiltro() {
  return (
    <>
      {filtro.conjuntos.map((bloque) => (
        <div key={bloque.nombre} className="tabla-marco">
          <table>
            <caption className="texto-eje" style={{ padding: ".6rem .85rem", textAlign: "left", captionSide: "top" }}>
              {TITULO_FILTRO[bloque.nombre] ?? bloque.titulo} — {bloque.carreras} races, {miles(bloque.vueltas)} laps.{" "}
              Usable laps: {miles(bloque.limpias_viejo)} under the old rule,{" "}
              {miles(bloque.limpias_nuevo)} under the new one.
            </caption>
            <thead>
              <tr>
                <th scope="col">Compound</th>
                <th scope="col" className="num" title="Old rule: 107 % of the driver's own best lap of the race.">
                  107 % rule
                </th>
                <th scope="col" className="num" title="New rule: the median of the lap's own stint, plus 1 %.">
                  Stint median
                </th>
                <th scope="col" className="num">Races improved</th>
                <th scope="col" className="num">p</th>
              </tr>
            </thead>
            <tbody>
              {bloque.por_compuesto.map((f) => {
                const fuerte = (f.p ?? 1) < 0.01;
                return (
                  <tr key={f.compuesto}>
                    <th scope="row">{NOMBRE[f.compuesto]}</th>
                    <td className="num">{f.desacuerdo_viejo.toFixed(4)}</td>
                    <td className="num" style={{ color: "#fff" }}>{f.desacuerdo_nuevo.toFixed(4)}</td>
                    <td className="num">{f.gana} of {f.de}</td>
                    <td className="num" style={{ color: fuerte ? "var(--intermedio)" : "var(--tenue)" }}>
                      {f.p === null ? "—" : f.p < 0.0001 ? "<0.0001" : f.p.toFixed(4)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ))}
    </>
  );
}
