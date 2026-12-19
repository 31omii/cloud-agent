import { createRoot } from "react-dom/client";
import { Layout } from "./components/Layout";
import { page } from "./components/ui";
import { Account, Home } from "./pages/Home";
import { Board } from "./pages/Board";
import { Edit, Team, Teams, Invitation } from "./pages/Teams";
import { Privacy, ModelKey, Connections } from "./pages/Settings";
import { ProjectDetails, Setup } from "./pages/Project";
import { NewSession } from "./pages/NewSession";
import { SessionPage } from "./pages/Session";
import { Review } from "./pages/Review";
import { History, Report } from "./pages/History";

const screens = {
  home: Home,
  login: Account,
  signup: Account,
  closed: Account,
  board: Board,
  form: Edit,
  teams: Teams,
  team: Team,
  invitation: Invitation,
  key: ModelKey,
  connections: Connections,
  privacy: Privacy,
  project: ProjectDetails,
  setup: Setup,
  new: NewSession,
  session: SessionPage,
  review: Review,
  history: History,
  report: Report,
};
const Screen = screens[page.screen as keyof typeof screens];
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
createRoot(document.getElementById("root")!).render(
  <Layout>
    <Screen />
  </Layout>,
);
