import { REPO } from "@/lib/datos";

const SECCIONES = [
  ["data", "The data"],
  ["result", "The result"],
  ["degradation", "Degradation"],
  ["pitstops", "Pit stops"],
  ["filter", "The filter"],
  ["agent", "The agent"],
  ["run", "Run it"],
];

export default function Barra() {
  return (
    <header className="barra">
      <div className="envoltura barra-interior">
        <a className="marca" href="#contenido" style={{ textDecoration: "none" }}>
          F1 <span>Pit Wall</span>
        </a>
        <nav aria-label="Sections">
          {SECCIONES.map(([id, texto]) => (
            <a key={id} href={`#${id}`}>{texto}</a>
          ))}
        </nav>
        <a className="repo" href={REPO} target="_blank" rel="noopener noreferrer">
          Source ↗
        </a>
      </div>
    </header>
  );
}
