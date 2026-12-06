// Le logo AnnualEdge (Étape 62, choisi par Omar) : le monogramme
// « Æ » blanc sur carré couleur encre, avec la petite étiquette
// « PDF » bleue en coin — la marque dessinée pour la page
// d'accueil « journal financier », appliquée à tout le site et
// à l'application pour garder une seule identité.

import React from "react";

export default function LogoMark({ size = 32 }) {
  return (
    <span
      className="ae-logo"
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <span
        className="ae-logo-ae"
        style={{ fontSize: Math.round(size * 0.58) }}
      >
        Æ
      </span>
      <span
        className="ae-logo-pdf"
        style={{ fontSize: Math.max(6, Math.round(size * 0.2)) }}
      >
        PDF
      </span>
    </span>
  );
}
