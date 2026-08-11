import { NavLink, Route, Routes } from "react-router-dom";
import { PipelineEditorPage } from "./pages/PipelineEditorPage";
import { NlPipelinePage } from "./pages/NlPipelinePage";
import { PipelinesPage } from "./pages/PipelinesPage";
import { RunsPage } from "./pages/RunsPage";
import { YamlPage } from "./pages/YamlPage";
import { PromptOptimizerPage } from "./pages/PromptOptimizerPage";

export default function App() {
  return (
    <div className="shell">
      <nav className="rail">
        <div className="rail__mark">
          <span className="eyebrow">dlt</span>
          <strong>Console d'ingestion</strong>
        </div>

        <div className="rail__nav">
          <NavLink to="/" end className="rail__link">
            Pipelines
          </NavLink>
          <NavLink to="/runs" className="rail__link">
            Chargements
          </NavLink>
          <NavLink to="/yaml" className="rail__link">
            Fichier YAML
          </NavLink>
          <NavLink to="/creer-par-description" className="rail__link">
            Assistant
          </NavLink>
          <NavLink to="/optimiseur-prompt" className="rail__link">
            Optimiseur de Prompt
          </NavLink>
        </div>

        <p className="rail__note">
          Un moteur écrit une fois, des pipelines déclarés en configuration.
          Ajouter un connecteur côté serveur suffit à le voir apparaître ici.
        </p>
      </nav>

      <main className="main">
        <Routes>
          <Route path="/" element={<PipelinesPage />} />
          <Route path="/pipelines/:id" element={<PipelineEditorPage />} />
          <Route path="/runs" element={<RunsPage />} />
          <Route path="/yaml" element={<YamlPage />} />
          <Route path="/creer-par-description" element={<NlPipelinePage />} />
          <Route path="/optimiseur-prompt" element={<PromptOptimizerPage />} />
        </Routes>
      </main>
    </div>
  );
}
