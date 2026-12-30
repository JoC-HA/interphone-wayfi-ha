# Interphone Fermax Way-Fi Plus : caméra pour Home Assistant

Intégration personnelle et non officielle, sans lien avec Fermax. Elle ajoute une
caméra qui lit l'image de la platine sur le réseau local (port 34567), à la demande.

- **Elle n'ouvre rien** : aucune commande d'ouverture n'est présente dans le code.
- Le service en ligne de Fermax sert à obtenir la clé vidéo, à la configuration puis
  si le moniteur refuse cette clé. Les images ne passent que par le réseau local.
- Seule l'empreinte du mot de passe est gardée dans Home Assistant.
- Testée avec un seul modèle : IDS94B3W.

## Installation

1. Home Assistant > Paramètres > Marketplace > ajouter ce dépôt (type : intégration).
2. Télécharger, puis redémarrer Home Assistant.
3. Paramètres > Appareils et services > Ajouter > « Interphone Way-Fi Plus ».

L'image est réutilisée pendant 5 secondes au plus. En cas d'échec, la caméra ne
renvoie rien, plutôt qu'une ancienne image.

## Remerciements

Le protocole a été compris grâce à la documentation de
[wibox-daemon](https://github.com/gnacho/wibox-daemon) et de
[golmar-quvii-ha](https://github.com/totoantibes/golmar-quvii-ha).
