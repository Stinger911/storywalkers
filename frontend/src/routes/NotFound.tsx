import { useNavigate } from "@solidjs/router";

import { ButtonRow, StartButton, StartPage } from "./start/StartUi";

export function NotFound() {
  const navigate = useNavigate();
  return (
    <StartPage>
      <h1 class="st-heading">Page not found</h1>
      <p class="st-lead">The page you are looking for does not exist.</p>
      <ButtonRow>
        <StartButton onClick={() => navigate("/", { replace: true })}>Back home</StartButton>
      </ButtonRow>
    </StartPage>
  );
}
