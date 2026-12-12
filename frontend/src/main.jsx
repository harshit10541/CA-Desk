import React from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import ClientCall from "./client/ClientCall.jsx";
import UploadPage from "./client/UploadPage.jsx";
import StaffApp from "./staff/StaffApp.jsx";

// Three apps, one bundle: /c/<link> is the client's call page, /u/<token> the
// upload page, everything else the CA web app.
function Root() {
  const path = window.location.pathname;
  const call = path.match(/^\/c\/(.+)$/);
  if (call) return <ClientCall linkToken={decodeURIComponent(call[1])} />;
  const upload = path.match(/^\/u\/(.+)$/);
  if (upload) return <UploadPage token={decodeURIComponent(upload[1])} />;
  return <StaffApp />;
}

createRoot(document.getElementById("root")).render(<Root />);
