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
// Étape 66 — ces cadres défilent horizontalement et touchent le
// bord gauche de l'écran : sans data-no-swipe, un drag qui part
// d'un tableau (ou d'un bloc de code) pour le faire défiler
// armait le glissement du menu, et le tableau ne défilait jamais.
// Le glissement de la page ne commande que la page ; le tableau
// garde son propre défilement.
function TableWrap({ children }) {
  return (
    <div className="md-table-wrap" data-no-swipe="">
      <table>{children}</table>
    </div>
  );
}

function PreWrap({ children }) {
  return <pre data-no-swipe="">{children}</pre>;
}

export default function Markdown({ children }) {
  return (
    <div className="md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{ table: TableWrap, pre: PreWrap }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
