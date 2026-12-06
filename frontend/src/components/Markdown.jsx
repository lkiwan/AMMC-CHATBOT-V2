// L'afficheur de réponses : transforme le markdown du modèle (tableaux compris, via remark-gfm) en vrai HTML propre.

import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

// Étape Mobile : chaque tableau est enveloppé dans un cadre
// qui défile horizontalement quand le tableau est plus large
// que la bulle. Avant, un tableau large (toutes les années,
// une comparaison) était ÉCRASÉ dans la largeur du téléphone :
// colonnes illisibles. Le cadre porte la bordure et le rayon ;
// le tableau, lui, garde sa largeur naturelle sur mobile
// (cellules sans retour à la ligne, voir le bloc ≤860px de
// styles.css) et s'étire à 100 % quand il est plus étroit.
function TableWrap({ children }) {
  return (
    <div className="md-table-wrap">
      <table>{children}</table>
    </div>
  );
}

export default function Markdown({ children }) {
  return (
    <div className="md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ table: TableWrap }}>
        {children}
      </ReactMarkdown>
    </div>
  );
}
