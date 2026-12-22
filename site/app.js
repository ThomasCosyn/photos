/*
 * Mémoire vive — page 100 % statique.
 *
 * 1. Le manifeste (manifest.json) est chiffré AES-256-GCM ; la clé est dérivée
 *    du mot de passe saisi (PBKDF2-SHA256, 210 000 itérations) via WebCrypto.
 *    Sans le mot de passe, le manifeste est illisible.
 * 2. La galerie est rendue par morceaux (scroll infini via IntersectionObserver,
 *    images en loading="lazy"), avec un placeholder flou (LQIP) si fourni.
 *
 * Les fonctions de chiffrement sont exportées (module.exports) pour être testées
 * sous Node ; sous Node, aucun code DOM n'est exécuté.
 */
(function (global) {
  'use strict';

  var PBKDF2_ITER = 210000;
  var MORCEAU = 24; // photos ajoutées à chaque passage du scroll infini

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

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      PBKDF2_ITER: PBKDF2_ITER,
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

  function afficher(manifest, key) {
    etat.manifest = manifest;
    if (manifest.title) { titre.textContent = manifest.title; document.title = manifest.title; }
    if (manifest.intro) { intro.textContent = manifest.intro; intro.hidden = false; }
    else { intro.hidden = true; }
    verrou.hidden = true;
    galerie.hidden = false;
    if (key) {
      crypto.subtle.exportKey('raw', key).then(function (brut) {
        try { storageChoisi().setItem('mv-cle', bytesToB64(new Uint8Array(brut))); } catch (e) { /* stockage indisponible */ }
      });
    }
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
  var cleEnCache = null;
  try { cleEnCache = sessionStorage.getItem('mv-cle') || localStorage.getItem('mv-cle'); } catch (e) { /* ignore */ }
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
