/*
 * Mémoire vive — page 100 % statique.
 *
 * 1. Le manifeste (manifest.json) est chiffré AES-256-GCM ; la clé est dérivée
 *    du mot de passe saisi (PBKDF2-SHA256, 210 000 itérations) via WebCrypto.
 *    Sans le mot de passe, le manifeste est illisible.
 * 2. La galerie est rendue par morceaux (scroll infini via IntersectionObserver,
 *    images en loading="lazy"), avec un placeholder flou (LQIP) si fourni.
 *
 * Quelques fonctions pures sont exportées (module.exports) pour être testées
 * sous Node ; sous Node, aucun code DOM n'est exécuté.
 */
(function (global) {
  'use strict';

  var PBKDF2_ITER = 210000;
  var MORCEAU = 24; // photos ajoutées à chaque passage du scroll infini
  var DUREE_CONNEXION_MS = 30 * 24 * 60 * 60 * 1000;
  var APPUI_LONG_MS = 550;
  var CLE_STOCKAGE = 'mv-cle';

  function encoderCleStockage(cle, persistant, maintenant) {
    return JSON.stringify({
      v: 1,
      cle: cle,
      expire: persistant ? maintenant + DUREE_CONNEXION_MS : null
    });
  }

  function decoderCleStockage(valeur, maintenant) {
    if (!valeur) return null;
    try {
      var data = JSON.parse(valeur);
      if (!data || data.v !== 1 || typeof data.cle !== 'string') return null;
      if (data.expire !== null && (typeof data.expire !== 'number' || !isFinite(data.expire))) {
        return null;
      }
      if (data.expire !== null && data.expire <= maintenant) return null;
      return data.cle;
    } catch (e) {
      return null;
    }
  }

  function b64ToBytes(b64) {
    var bin = atob(b64);
    var out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function bytesToB64(bytes) {
    var s = '';
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s);
  }

  function deriveKey(password, salt, iterations) {
    var base = crypto.subtle.importKey(
      'raw', new TextEncoder().encode(password), 'PBKDF2', false, ['deriveKey']
    );
    return base.then(function (cleBase) {
      return crypto.subtle.deriveKey(
        { name: 'PBKDF2', salt: salt, iterations: iterations, hash: 'SHA-256' },
        cleBase,
        { name: 'AES-GCM', length: 256 },
        true, // extractible : on peut la mettre en cache (sessionStorage/localStorage)
        ['encrypt', 'decrypt']
      );
    });
  }

  function decryptWithKey(key, envelope) {
    var params = { name: 'AES-GCM', iv: b64ToBytes(envelope.iv) };
    return crypto.subtle.decrypt(params, key, b64ToBytes(envelope.data)).then(function (clair) {
      return JSON.parse(new TextDecoder().decode(clair));
    });
  }

  function decryptEnvelope(password, envelope) {
    return deriveKey(password, b64ToBytes(envelope.salt), envelope.iter).then(function (key) {
      return decryptWithKey(key, envelope).then(function (manifest) {
        return { manifest: manifest, key: key };
      });
    });
  }

  function nomFichierTelechargement(photo) {
    var nom = photo.name || 'photo';
    var src = photo.src.split('?')[0];
    var extension = src.indexOf('.') === -1 ? '' : src.split('.').pop().toLowerCase();
    if (extension === 'webp' && !/\.webp$/i.test(nom)) {
      return nom.replace(/\.[^.]*$/, '') + '.webp';
    }
    return nom;
  }

  function ajouterActionsPhoto(wrap, img, photo, ouvrirDetails) {
    var actions = document.createElement('div');
    actions.className = 'photo-actions';

    var info = document.createElement('button');
    info.type = 'button';
    info.className = 'photo-action';
    info.textContent = 'i';
    info.title = 'Chemin Nextcloud (ou appui long sur la photo)';
    info.setAttribute('aria-label', 'Voir le chemin Nextcloud de ' + (photo.name || 'la photo'));
    info.addEventListener('click', function () { ouvrirDetails(photo); });

    var telecharger = document.createElement('a');
    telecharger.className = 'photo-action';
    telecharger.href = photo.src;
    telecharger.download = nomFichierTelechargement(photo);
    telecharger.target = '_blank';
    telecharger.rel = 'noopener';
    telecharger.textContent = '↓';
    telecharger.title = 'Télécharger';
    telecharger.setAttribute('aria-label', 'Télécharger ' + (photo.name || 'la photo'));

    actions.appendChild(info);
    actions.appendChild(telecharger);
    wrap.appendChild(actions);

    var minuteur = null;
    var debutX = 0;
    var debutY = 0;

    function annulerAppui() {
      if (minuteur !== null) {
        clearTimeout(minuteur);
        minuteur = null;
      }
    }

    img.addEventListener('pointerdown', function (ev) {
      if (ev.button !== 0) return;
      annulerAppui();
      debutX = ev.clientX;
      debutY = ev.clientY;
      minuteur = setTimeout(function () {
        minuteur = null;
        ouvrirDetails(photo);
      }, APPUI_LONG_MS);
    });
    img.addEventListener('pointermove', function (ev) {
      if (Math.abs(ev.clientX - debutX) > 10 || Math.abs(ev.clientY - debutY) > 10) {
        annulerAppui();
      }
    });
    img.addEventListener('pointerup', annulerAppui);
    img.addEventListener('pointercancel', annulerAppui);
    img.addEventListener('pointerleave', annulerAppui);
    img.addEventListener('contextmenu', function (ev) {
      ev.preventDefault();
      annulerAppui();
      ouvrirDetails(photo);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      PBKDF2_ITER: PBKDF2_ITER,
      DUREE_CONNEXION_MS: DUREE_CONNEXION_MS,
      APPUI_LONG_MS: APPUI_LONG_MS,
      encoderCleStockage: encoderCleStockage,
      decoderCleStockage: decoderCleStockage,
      nomFichierTelechargement: nomFichierTelechargement,
      ajouterActionsPhoto: ajouterActionsPhoto,
      b64ToBytes: b64ToBytes,
      bytesToB64: bytesToB64,
      deriveKey: deriveKey,
      decryptWithKey: decryptWithKey,
      decryptEnvelope: decryptEnvelope
    };
  }

  if (typeof document === 'undefined') return; // sous Node : on s'arrête là

  var galerie = document.getElementById('galerie');
  var sentinelle = document.getElementById('sentinelle');
  var fin = document.getElementById('fin');
  var verrou = document.getElementById('verrou');
  var form = document.getElementById('form-verrou');
  var champ = document.getElementById('motdepasse');
  var bouton = document.getElementById('bouton');
  var erreur = document.getElementById('erreur');
  var rester = document.getElementById('rester');
  var titre = document.getElementById('titre');
  var intro = document.getElementById('intro');
  var details = document.getElementById('details-photo');
  var detailsNom = document.getElementById('details-nom');
  var detailsChemin = document.getElementById('details-chemin');
  var copierChemin = document.getElementById('copier-chemin');
  var telechargerDetails = document.getElementById('telecharger-details');
  var fermerDetails = document.getElementById('fermer-details');

  var etat = { manifest: null, index: 0, dernierLabel: null, observateur: null };
  var tentatives = 0;

  function fetchManifest() {
    return fetch('manifest.json', { cache: 'no-store' }).then(function (r) {
      if (!r.ok) throw new Error('manifest.json : HTTP ' + r.status);
      return r.json();
    });
  }

  function storageChoisi() {
    return (rester && rester.checked) ? localStorage : sessionStorage;
  }

  function sauvegarderCle(key) {
    var stockage = storageChoisi();
    crypto.subtle.exportKey('raw', key).then(function (brut) {
      try {
        var persistant = stockage === localStorage;
        var cle = bytesToB64(new Uint8Array(brut));
        stockage.setItem(CLE_STOCKAGE, encoderCleStockage(cle, persistant, Date.now()));
        var autreStockage = persistant ? sessionStorage : localStorage;
        autreStockage.removeItem(CLE_STOCKAGE);
      } catch (e) { return; }
    });
  }

  function lireCleStockage(stockage) {
    try {
      var valeur = stockage.getItem(CLE_STOCKAGE);
      var cle = decoderCleStockage(valeur, Date.now());
      if (valeur && !cle) stockage.removeItem(CLE_STOCKAGE);
      return cle;
    } catch (e) {
      return null;
    }
  }

  function afficher(manifest, key) {
    etat.manifest = manifest;
    if (manifest.title) { titre.textContent = manifest.title; document.title = manifest.title; }
    if (manifest.intro) { intro.textContent = manifest.intro; intro.hidden = false; }
    else { intro.hidden = true; }
    verrou.hidden = true;
    galerie.hidden = false;
    if (key) sauvegarderCle(key);
    rendreMorceau();
    if ('IntersectionObserver' in window) {
      etat.observateur = new IntersectionObserver(function (entrees) {
        if (entrees.some(function (e) { return e.isIntersecting; })) rendreMorceau();
      });
      etat.observateur.observe(sentinelle);
    } else {
      while (etat.index < etat.manifest.photos.length) rendreMorceau();
    }
  }

  function ouvrirDetails(photo) {
    detailsNom.textContent = photo.name || 'Photo';
    detailsChemin.value = photo.path || '';
    detailsChemin.placeholder = 'Chemin Nextcloud indisponible';
    copierChemin.disabled = !photo.path;
    copierChemin.textContent = 'Copier le chemin';
    telechargerDetails.href = photo.src;
    telechargerDetails.download = nomFichierTelechargement(photo);
    if (!details.open) {
      if (typeof details.showModal === 'function') details.showModal();
      else details.setAttribute('open', '');
    }
  }

  function fermerDetailsPhoto() {
    if (typeof details.close === 'function') details.close();
    else details.removeAttribute('open');
  }

  function rendreMorceau() {
    var photos = etat.manifest.photos;
    var modeQuotidien = etat.manifest.mode === 'daily';
    var finIndex = Math.min(etat.index + MORCEAU, photos.length);
    for (var i = etat.index; i < finIndex; i++) {
      var p = photos[i];
      var fig = document.createElement('figure');
      fig.className = 'ph';
      var afficherLabel = modeQuotidien || p.label !== etat.dernierLabel;
      if (afficherLabel && p.label) {
        var cap = document.createElement('figcaption');
        cap.textContent = p.label;
        fig.appendChild(cap);
        etat.dernierLabel = p.label;
      }
      var wrap = document.createElement('div');
      wrap.className = 'imgwrap';
      if (p.w && p.h) wrap.style.aspectRatio = p.w + ' / ' + p.h;
      if (p.lqip) wrap.style.backgroundImage = 'url(' + p.lqip + ')';
      var img = document.createElement('img');
      img.src = p.src;
      img.alt = p.name || '';
      img.loading = 'lazy';
      img.decoding = 'async';
      if (p.w) img.width = p.w;
      if (p.h) img.height = p.h;
      img.addEventListener('load', function () { this.classList.add('ok'); });
      wrap.appendChild(img);
      ajouterActionsPhoto(wrap, img, p, ouvrirDetails);
      fig.appendChild(wrap);
      galerie.insertBefore(fig, sentinelle);
    }
    etat.index = finIndex;
    if (etat.index >= photos.length) {
      sentinelle.hidden = true;
      fin.hidden = false;
      if (etat.observateur) etat.observateur.disconnect();
    }
  }

  function verrouiller(busy) {
    bouton.disabled = !!busy;
    champ.disabled = !!busy;
    bouton.textContent = busy ? 'Déverrouillage…' : 'Déverrouiller';
  }

  // Bouton « voir » : affiche le mot de passe tapé (utile contre l'autocapitalisation
  // du clavier mobile et les espaces invisibles copiés depuis KeePass).
  var voir = document.getElementById('voir');
  if (voir) {
    voir.addEventListener('click', function () {
      champ.type = champ.type === 'password' ? 'text' : 'password';
    });
  }

  fermerDetails.addEventListener('click', fermerDetailsPhoto);
  details.addEventListener('click', function (ev) {
    if (ev.target === details) fermerDetailsPhoto();
  });
  details.addEventListener('close', function () {
    copierChemin.textContent = 'Copier le chemin';
  });
  copierChemin.addEventListener('click', function () {
    function copieDeSecours() {
      detailsChemin.focus();
      detailsChemin.select();
      var copie = document.execCommand && document.execCommand('copy');
      copierChemin.textContent = copie ? 'Copié' : 'Chemin sélectionné';
    }

    detailsChemin.focus();
    detailsChemin.select();
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(detailsChemin.value).then(function () {
        copierChemin.textContent = 'Copié';
      }).catch(copieDeSecours);
    } else {
      copieDeSecours();
    }
  });

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    erreur.hidden = true;
    verrouiller(true);
    // WebCrypto exige un contexte sécurisé : en HTTP, rien ne peut marcher.
    if (!window.crypto || !crypto.subtle) {
      erreur.textContent = 'Page ouverte en HTTP : WebCrypto exige HTTPS (https://…).';
      erreur.hidden = false;
      verrouiller(false);
      return;
    }
    var mdp = champ.value;
    // Essaie le mot de passe exact, puis sa version trimée (espace de fin copié…).
    var candidats = mdp !== mdp.trim() ? [mdp, mdp.trim()] : [mdp];
    fetchManifest().then(function (env) {
      function essaie(i) {
        if (i >= candidats.length) throw new Error('mot de passe incorrect');
        return decryptEnvelope(candidats[i], env).catch(function () { return essaie(i + 1); });
      }
      return essaie(0);
    })
      .then(function (res) {
        champ.value = '';
        tentatives = 0;
        erreur.textContent = '';
        afficher(res.manifest, res.key);
      })
      .catch(function () {
        verrouiller(false);
        erreur.textContent = erreur.textContent || '✕';
        erreur.hidden = false;
        tentatives += 1;
        if (tentatives >= 3) {
          bouton.disabled = true;
          setTimeout(function () { bouton.disabled = false; tentatives = 0; }, 3000);
        }
        champ.focus();
        champ.select();
      });
  });

  // PWA : enregistre le service worker (hors-ligne + installable).
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('sw.js').catch(function () { /* non bloquant */ });
  }

  // Reconnexion automatique si une clé est déjà en cache (session ou appareil).
  var cleSession = lireCleStockage(sessionStorage);
  var cleLocale = lireCleStockage(localStorage);
  var cleEnCache = cleSession || cleLocale;
  if (cleEnCache) {
    var cleBrute = b64ToBytes(cleEnCache);
    crypto.subtle.importKey('raw', cleBrute, { name: 'AES-GCM' }, false, ['decrypt'])
      .then(function (key) {
        return fetchManifest().then(function (env) {
          return decryptWithKey(key, env).then(function (manifest) { afficher(manifest, null); });
        });
      })
      .catch(function () {
        try { sessionStorage.removeItem('mv-cle'); localStorage.removeItem('mv-cle'); } catch (e) { /* ignore */ }
      });
  }
})(typeof window !== 'undefined' ? window : globalThis);
