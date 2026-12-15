import Barra from "@/components/Barra";
import CalculadoraParada from "@/components/CalculadoraParada";
import Cobertura from "@/components/Cobertura";
import CostoPorCircuito from "@/components/CostoPorCircuito";
import CurvaDegradacion from "@/components/CurvaDegradacion";
import ExploradorStint from "@/components/ExploradorStint";
import TablaFiltro from "@/components/TablaFiltro";
import TablaValidacion from "@/components/TablaValidacion";
import {
  COLOR, NOMBRE, REPO, conSigno, degradacion, filtro, miles, paradas, temporadas, validacion,
  type Compuesto,
} from "@/lib/datos";

const COMPUESTOS: Compuesto[] = ["SOFT", "MEDIUM", "HARD", "INTERMEDIATE"];
const duro = validacion.por_compuesto.find((c) => c.compuesto === "HARD")!;
const confirmacion = filtro.conjuntos.find((c) => c.nombre === "confirmacion")!;
const confirmacionDuro = confirmacion.por_compuesto.find((f) => f.compuesto === "HARD")!;

export default function Pagina() {
  return (
    <>
      <Barra />
      <main id="contenido" className="envoltura">

        {/* ------------------------------------------------------------------ portada */}
        <section className="portada">
          <p className="etiqueta">Data engineering · Claude Agent SDK · OpenF1</p>
          <h1>Measuring what a Formula 1 tyre actually costs you.</h1>
          <p className="bajada">
            An autonomous agent reads the public OpenF1 timing API and turns it into something a
            strategist could use: how much pace a tyre loses per lap, what a pit stop really costs
            against the cars that stayed out, and — the part most projects skip — whether any of
            it predicts a race the model has never seen.
          </p>
          <p className="bajada">
            It mostly does not. That is the most interesting thing here, and this page leads with
            it rather than burying it.
          </p>

          <div className="cifras">
            <div>
              <span className="valor">{temporadas.carreras}</span>
              <span className="nombre">races, 2024–2026</span>
            </div>
            <div>
              <span className="valor">{miles(temporadas.vueltas)}</span>
              <span className="nombre">laps read</span>
            </div>
            <div>
              <span className="valor">{miles(temporadas.limpias)}</span>
              <span className="nombre">laps usable ({temporadas.porcentaje_limpias}%)</span>
            </div>
            <div>
              <span className="valor">{miles(paradas.paradas)}</span>
              <span className="nombre">pit stops</span>
            </div>
            <div>
              <span className="valor">9</span>
              <span className="nombre">agent tools</span>
            </div>
            <div>
              <span className="valor">173</span>
              <span className="nombre">tests, none touch the network</span>
            </div>
          </div>
        </section>

        {/* ------------------------------------------------------------------ los datos */}
        <section id="data">
          <p className="etiqueta">The data</p>
          <h2>Three seasons, and an honest account of what had to be thrown away</h2>
          <p className="sumario">
            A lap time only means something if it was a lap the driver was actually trying to
            drive fast. Safety cars, in-laps, out-laps and traffic all produce lap times that have
            nothing to do with the tyre. Seven rules decide what counts, applied in a fixed order,
            and only {temporadas.porcentaje_limpias}% of the laps survive them.
          </p>
          <Cobertura />
          <div className="nota">
            <p>
              <strong>The excluded laps are not deleted.</strong> Every one of the{" "}
              {miles(temporadas.vueltas)} laps is in the published CSVs with the reason it was
              excluded, so anyone can disagree with a rule and re-run the numbers without it.
              That is also what made it possible to change the pace filter later without asking
              the API for anything again.
            </p>
          </div>
        </section>

        {/* ------------------------------------------------------------------ el resultado */}
        <section id="result">
          <p className="etiqueta">The result</p>
          <h2>A model has to predict a race it has never seen</h2>
          <p className="sumario">
            Every race is held out in turn, the slope is estimated from the other{" "}
            {validacion.carreras - 1}, and the prediction is checked against what that race
            actually did. {validacion.carreras} races, {validacion.circuitos} circuits,{" "}
            {miles(validacion.vueltas)} laps. Laps from one race are never split between training
            and test — lap 14 and lap 15 of the same stint would land on both sides and the score
            would come out pretty and false.
          </p>

          <TablaValidacion />

          <div className="rejilla tres">
            <div className="tarjeta">
              <h3>Nothing beats nothing</h3>
              <p>
                On Medium, assuming the tyre does not degrade at all predicts the next race{" "}
                <strong>better</strong> than a calendar-wide slope. Not significantly worse —
                better.
              </p>
            </div>
            <div className="tarjeta">
              <h3>The one finding died</h3>
              <p>
                Circuit history used to beat the calendar {36} of {55} times on Hard,{" "}
                p = 0.030. Measuring the laps better dropped it to{" "}
                {duro.circuito_vs_calendario.gana} of {duro.circuito_vs_calendario.de}, p ={" "}
                {duro.circuito_vs_calendario.p?.toFixed(3)}.
              </p>
            </div>
            <div className="tarjeta">
              <h3>And not because of noise</h3>
              <p>
                The noise floor on Hard <em>fell</em> from 0.0033 to{" "}
                {duro.piso_de_ruido.toFixed(4)} s/lap. Each race was measured more precisely and
                the advantage still failed to appear.
              </p>
            </div>
          </div>

          <div className="nota">
            <p>
              <strong>Why this is the honest version.</strong> The finding that circuit history
              predicts better was real, published in this repo, and then knocked down by a later
              change to how laps are filtered — a change that was validated on its own terms,
              against data it had not been tuned on. Keeping the dead finding visible in the git
              history, instead of quietly restating the conclusion, is the only way a reader can
              tell the difference between a result and a result that was kept because it was
              flattering.
            </p>
          </div>
        </section>

        {/* ------------------------------------------------------------------ degradación */}
        <section id="degradation">
          <p className="etiqueta">Degradation</p>
          <h2>What the tyre actually does, by compound</h2>
          <p className="sumario">
            What is measured here is <strong>pace lost to tyre age</strong>, not physical wear:
            wear is not public data and conflating the two would be a lie dressed as a metric.
            Each lap is compared with the average of its own stint, which is what removes the car,
            the circuit and the day from the comparison.
          </p>

          <CurvaDegradacion />

          <div className="tabla-marco">
            <table>
              <caption className="texto-eje" style={{ padding: ".6rem .85rem", textAlign: "left", captionSide: "top" }}>
                Net slope in seconds per lap of tyre age, with its clustered standard error. Errors
                are grouped by stint: laps inside one stint share a tyre, a fuel load and a piece of
                traffic, so treating them as independent observations would make the error bars
                two to three times too narrow.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Compound</th>
                  <th scope="col" className="num">2024</th>
                  <th scope="col" className="num">2025</th>
                  <th scope="col" className="num">2026</th>
                  <th scope="col" className="num">All</th>
                  <th scope="col" className="num">Laps</th>
                  <th scope="col" className="num">Stints</th>
                </tr>
              </thead>
              <tbody>
                {COMPUESTOS.map((c) => {
                  const b = degradacion.por_compuesto[c];
                  return (
                    <tr key={c}>
                      <th scope="row">
                        <span aria-hidden style={{
                          display: "inline-block", width: 9, height: 9, borderRadius: 2,
                          background: COLOR[c], marginRight: ".5rem",
                        }} />
                        {NOMBRE[c]}
                      </th>
                      {[2024, 2025, 2026].map((y) => {
                        const a = b.por_temporada.find((t) => t.year === y);
                        return (
                          <td key={y} className="num">
                            {a ? conSigno(a.pendiente_neta) : "—"}
                            {a && <span style={{ color: "var(--tenue)" }}> ±{a.error.toFixed(4)}</span>}
                          </td>
                        );
                      })}
                      <td className="num" style={{ color: "#fff" }}>
                        {b.total ? conSigno(b.total.pendiente_neta) : "—"}
                      </td>
                      <td className="num" style={{ color: "var(--tenue)" }}>{miles(b.total?.vueltas ?? 0)}</td>
                      <td className="num" style={{ color: "var(--tenue)" }}>{b.total?.stints ?? 0}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="nota">
            <p>
              <strong>Read the sign before you read the number.</strong> These pooled slopes are{" "}
              <em>net</em>: tyre degradation minus the fuel burning off. Negative means the car got
              faster as the stint went on, because a lighter car beats an older tyre. That is not
              an error — it is the reason &ldquo;no degradation&rdquo; is such a hard baseline to
              beat, and the reason a calendar average describes no race in particular.
            </p>
            <p>
              Separating tyre from fuel needs the <em>pure</em> slope, and inside a stint tyre age
              and laps remaining add up to a constant by construction — verified to machine zero
              across 3,187 stints. It can only be identified by comparing different stints within
              the same race, which means it cannot be validated by holding races out. The repo
              reports it where it is estimable, with that caveat attached; this page does not put a
              number on the wall that its own test cannot check.
            </p>
          </div>

          <h3 style={{ marginTop: "2.5rem" }}>One stint, and how easy it is to steer</h3>
          <ExploradorStint />
        </section>

        {/* ------------------------------------------------------------------ paradas */}
        <section id="pitstops">
          <p className="etiqueta">Pit stops</p>
          <h2>What a stop costs against the cars that stayed out</h2>
          <p className="sumario">
            The API publishes how long a car spent in the pit lane. That is not what a stop costs.
            The cost is measured here against the driver&rsquo;s own pace in the same stint: the
            in-lap and the out-lap are compared with the five usable laps nearest to them, and the
            two losses are added up.
          </p>

          <div className="rejilla tres">
            <div className="tarjeta">
              <span className="grande">{paradas.costo_mediano} s</span>
              <p>Median cost of a green-flag stop, over {miles(paradas.en_carrera_normal)} stops.</p>
            </div>
            <div className="tarjeta">
              <span className="grande">{paradas.costo_mediano_bajo_neutralizacion} s</span>
              <p>
                Under a safety car, over {paradas.bajo_neutralizacion} stops — less than a second
                cheaper. Stopping behind the safety car is not free; what it saves is track
                position, which this does not measure.
              </p>
            </div>
            <div className="tarjeta">
              <span className="grande">{paradas.perfil.calentamiento.mediana_seg} s</span>
              <p>
                The warm-up lap, the one everyone says costs you. Over{" "}
                {miles(paradas.perfil.calentamiento.paradas)} stops it costs nothing measurable.
                The whole loss is the out-lap, and the out-lap is pit lane.
              </p>
            </div>
          </div>

          <CostoPorCircuito />

          <div className="rejilla dos">
            <CalculadoraParada />
            <div className="tarjeta">
              <h3>The traffic result, including the part that kills it</h3>
              <p style={{ marginBottom: ".8rem" }}>
                Folklore says rejoining in traffic ruins a stop. Of{" "}
                {miles(paradas.trafico.normal.con_gap_medido)} stops with a measured gap,{" "}
                {paradas.trafico.normal.en_trafico.paradas} rejoined within{" "}
                {paradas.trafico.normal.umbral_segundos} s of the car ahead, and their gain per lap
                is {paradas.trafico.normal.en_trafico.ganancia_por_vuelta} s against{" "}
                {paradas.trafico.normal.a_pista_libre.ganancia_por_vuelta} s into free air. Right
                direction, small size.
              </p>
              <p style={{ marginBottom: 0 }}>
                Then tighten the threshold to {paradas.trafico.apretado.umbral_segundos} s, where
                the aerodynamic penalty should be <em>worse</em>:{" "}
                <strong style={{ color: "#fff" }}>
                  {paradas.trafico.apretado.en_trafico.ganancia_por_vuelta} against{" "}
                  {paradas.trafico.apretado.a_pista_libre.ganancia_por_vuelta}
                </strong>
                . The effect vanishes. It is composition — who stops near whom — not dirty air. The
                tool reports this against its own first result, and the field is documented as not
                usable as a causal filter.
              </p>
            </div>
          </div>

          <p style={{ color: "var(--tenue)", fontSize: ".92rem" }}>
            {paradas.paradas - paradas.medibles} of the {miles(paradas.paradas)} stops cannot be
            measured at all, {paradas.motivos_no_calculable["sin_ritmo_de_campo"]} of them because
            half the grid stopped on the same lap and there was nobody left to compare against.
            That is a real limit of the race, not of the API, and more data does not fix it.
          </p>
        </section>

        {/* ------------------------------------------------------------------ el filtro */}
        <section id="filter">
          <p className="etiqueta">The filter</p>
          <h2>How to judge a lap filter without cheating</h2>
          <p className="sumario">
            The old rule dropped any lap slower than 107 % of the driver&rsquo;s best lap of the
            race. Comparing against the best lap of the race means comparing against different
            conditions: a wet first stint, an early safety car, and the benchmark is set by a lap
            that has nothing to do with the one being judged. The new rule compares each lap with
            the median of <em>its own stint</em>.
          </p>
          <ul className="limpia">
            <li>
              <strong>Not by the regression residual.</strong> Dropping the laps that fit worst
              always lowers the residual. Every filter &ldquo;wins&rdquo;.
            </li>
            <li>
              <strong>Not by out-of-sample error either.</strong> That is dominated by real
              variation between races, roughly 0.02 s/lap, while the filter moves noise of about
              0.003.
            </li>
            <li>
              <strong>By agreement between halves of the same grid.</strong> Split the drivers of
              each race into two random halves, fit the same compound in each, and measure how far
              apart the two answers land. Trimming laps stint by stint cannot manufacture agreement
              between different cars. {filtro.particiones} random splits per race.
            </li>
          </ul>

          <TablaFiltro />

          <div className="nota">
            <p>
              <strong>The threshold was chosen on two seasons and confirmed once on the third.</strong>{" "}
              Ten variants across three compounds is thirty comparisons, and the best p-value out
              of thirty does not survive a correction for multiple comparisons. So 1 % was picked
              looking only at 2024–2025, and checked exactly once against 2026, which had no part
              in choosing it: {confirmacionDuro.gana} of {confirmacionDuro.de} races improved on
              Hard, p = {confirmacionDuro.p?.toFixed(4)}.
            </p>
            <p>
              It also keeps <strong>fewer</strong> laps, not more — 54,122 against 57,894 across
              the three seasons. Reporting only the laps it rescued would be selling the change
              rather than measuring it.
            </p>
          </div>
        </section>

        {/* ------------------------------------------------------------------ el agente */}
        <section id="agent">
          <p className="etiqueta">The agent</p>
          <h2>The agent cannot run code, and that is the design</h2>
          <p className="sumario">
            The agent is built on the Claude Agent SDK with an in-process MCP server exposing nine
            tools. It has <code>Read</code>, <code>Write</code> and <code>Edit</code> — and no
            shell. Every heavy calculation lives inside a tool, so the agent cannot invent a number
            or a method, and every figure in its report traces back to a specific tool call.
          </p>

          <div className="rejilla dos">
            <div className="tarjeta">
              <h3>Tool descriptions are prompt</h3>
              <p>
                The agent decides what to do next by reading them, so a description that cites a
                column which does not exist sends it hunting and then improvising. A test extracts
                every back-quoted name from every description and requires it to exist in a real
                column list or schema.
              </p>
            </div>
            <div className="tarjeta">
              <h3>Econometrics in the standard library</h3>
              <p>
                No numpy, no pandas. Fixed effects by within-group centring (Frisch–Waugh–Lovell),
                clustered standard errors, DerSimonian–Laird between-circuit variance, sign tests
                from <code>math.comb</code>. Each one is tested against a synthetic case with a
                known answer.
              </p>
            </div>
            <div className="tarjeta">
              <h3>Never ask the API twice</h3>
              <p>
                OpenF1&rsquo;s free tier allows a few requests per second, and the per-minute cap
                bites before its stated limit — measured, after a season run lost eight consecutive
                races to 429s. Everything is cached in memory-only Redis; a season downloads once,
                then costs nothing.
              </p>
            </div>
            <div className="tarjeta">
              <h3>Tests that can fail in both directions</h3>
              <p>
                173 tests run in about two seconds and none of them touches the network — the HTTP
                client is replaced with one that raises. One suite recomputes every figure quoted
                in the project&rsquo;s own documentation from the CSVs and requires the exact text
                to still be there, so data and prose cannot drift apart.
              </p>
            </div>
          </div>

          <p style={{ color: "var(--tenue)", fontSize: ".92rem" }}>
            What continuous integration does <em>not</em> check is whether the figures are{" "}
            <em>right</em>. It checks that the documents agree with the CSVs and that the CSVs
            agree with themselves. Whether the method behind them is the right method is still a
            matter of reading the result and doubting it.
          </p>
        </section>

        {/* ------------------------------------------------------------------ correrlo */}
        <section id="run">
          <p className="etiqueta">Run it</p>
          <h2>Everything on this page is reproducible offline</h2>
          <p className="sumario">
            The CSVs are in the repository. Re-deriving the figures needs no API key, no network
            and no Redis — only the published data.
          </p>
          <pre><code>{`git clone ${REPO}.git && cd F1
uv sync

uv run pytest                                    # 173 tests, ~2 s, no network
uv run python scripts/comparar_filtros.py        # the lap-filter evidence, from raw columns
uv run python scripts/exportar_tablero.py        # regenerate every number on this page
uv run datos_f1.py validar_por_carreras 'years=[2024,2025,2026]'

uv run agente.py mision_degradacion.md           # a full agent run (needs a Claude session)`}</code></pre>

          <div className="rejilla tres">
            <div className="tarjeta">
              <h3>The mission</h3>
              <p>
                What the agent is asked is a markdown file. Pointing it at another race means
                editing one line.{" "}
                <a href={`${REPO}/blob/main/mision_degradacion.md`} target="_blank" rel="noopener noreferrer">
                  mision_degradacion.md ↗
                </a>
              </p>
            </div>
            <div className="tarjeta">
              <h3>What it produced</h3>
              <p>
                Two full audit reports written by the agent, eleven sections each, every figure
                traceable to a tool call.{" "}
                <a href={`${REPO}/blob/main/salidas/f1_imola_2024_auditoria.md`} target="_blank" rel="noopener noreferrer">
                  Imola 2024 ↗
                </a>{" "}
                ·{" "}
                <a href={`${REPO}/blob/main/salidas/f1_hungaroring_2024_auditoria.md`} target="_blank" rel="noopener noreferrer">
                  Hungaroring 2024 ↗
                </a>
              </p>
            </div>
            <div className="tarjeta">
              <h3>The raw numbers</h3>
              <p>
                The JSON behind this page, exactly as the export script wrote it:{" "}
                <a href="/data/validacion.json">validation</a> ·{" "}
                <a href="/data/degradacion.json">degradation</a> ·{" "}
                <a href="/data/paradas.json">pit stops</a> ·{" "}
                <a href="/data/filtro.json">filter</a> ·{" "}
                <a href="/data/temporadas.json">coverage</a>
              </p>
            </div>
          </div>
        </section>
      </main>

      <footer>
        <div className="envoltura">
          <p>
            Built with the Claude Agent SDK and the public{" "}
            <a href="https://openf1.org" target="_blank" rel="noopener noreferrer">OpenF1</a> API.
            Not affiliated with Formula 1, the FIA or any team. Figures on this page are generated
            from the repository&rsquo;s CSVs by{" "}
            <code>scripts/exportar_tablero.py</code> and are checked against those CSVs by the test
            suite on every commit.
          </p>
          <p style={{ marginBottom: 0 }}>
            <a href={REPO} target="_blank" rel="noopener noreferrer">Source on GitHub ↗</a>
          </p>
        </div>
      </footer>
    </>
  );
}
