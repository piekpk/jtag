import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
  StyleSheet,
  Text,
  View,
  TextInput,
  TouchableOpacity,
  KeyboardAvoidingView,
  Platform,
  SafeAreaView,
  ActivityIndicator,
  Image,
} from 'react-native';
import { router } from 'expo-router';
import * as WebBrowser from 'expo-web-browser';
import * as Google from 'expo-auth-session/providers/google';
import * as Facebook from 'expo-auth-session/providers/facebook';
import { useAuthRequest, exchangeCodeAsync } from 'expo-auth-session';
import { showAlert } from './themedAlert.js';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { WebView } from 'react-native-webview';
// Inline hCaptcha loader, bundled with @hcaptcha/react-native-hcaptcha:
// it loads api.js the same way the library does. The page below only
// ever renders the checkbox — it never executes it.
import hCaptchaLoaderInlineScript from '@hcaptcha/loader/inline';
import { API_URL } from './config.js';
import { saveSession } from './auth.js';
import {
  GOOGLE_WEB_CLIENT_ID,
  GOOGLE_ANDROID_CLIENT_ID,
  GOOGLE_IOS_CLIENT_ID,
  googleConfigured,
  filledIn,
} from './googleConfig.js';
import { FB_APP_ID, facebookConfigured } from './facebookConfig.js';
import {
  X_CLIENT_ID,
  X_AUTHORIZATION_ENDPOINT,
  X_TOKEN_ENDPOINT,
  X_REDIRECT_URI,
  xConfigured,
} from './xConfig.js';

WebBrowser.maybeCompleteAuthSession();

// Type-only: react-native-webview injects ReactNativeWebView into the
// WebView's window, and the hCaptcha patch below reads it. This tells
// tsc the property exists; it changes nothing at runtime.
declare global {
  interface Window {
    ReactNativeWebView: {
      postMessage: (message: string, targetOrigin?: string, transfer?: unknown) => void;
    };
  }
}

// Copied verbatim from @hcaptcha/react-native-hcaptcha (Hcaptcha.js):
// the library injects this into its WebView on every load. It redefines
// ReactNativeWebView.postMessage so its toString() looks like a plain
// native function, hiding the React Native bridge from hCaptcha's
// scripts. Without it the widget can refuse to paint — a blank box
// with no error callback.
const patchPostMessageJsCode = `(${String(function () {
  var originalPostMessage = window.ReactNativeWebView.postMessage;
  var patchedPostMessage = function (message, targetOrigin, transfer) {
    originalPostMessage(message, targetOrigin, transfer);
  };
  patchedPostMessage.toString = function () {
    return String(Object.hasOwnProperty).replace(
      'hasOwnProperty',
      'postMessage'
    );
  };
  window.ReactNativeWebView.postMessage = patchedPostMessage;
})})();`;

// hCaptcha checkbox page, rendered directly in a WebView.
//
// Fresh re-add (Dec 2): the previous custom WebView showed a blank box
// and never reported back. This page mirrors the HTML
// @hcaptcha/react-native-hcaptcha builds — the path that rendered the
// widget on this device: same loader, same api.js
// (https://hcaptcha.com/1/api.js), same host
// (<sitekey>.react-native.hcaptcha.com), same render call — but it
// only ever renders: nothing calls hcaptcha.execute(), so the
// challenge can never start (or solve) itself, and the checkbox waits
// for the user to tap it.
//
// Differences from the previous hand-rolled page that stayed blank:
// no <style> flexbox layout and no loading <div> inside the page
// (the library's page is bare — just the container div; the loading
// line is native, above the WebView), and the page reports each stage
// back ('page-loaded', 'rendered', 'render-empty', 'error') so a
// failure is visible instead of a silent blank box.
//
// Why not the @hcaptcha/react-native-hcaptcha <Hcaptcha> component?
// Its source — 4.1.0, the version installed here, and 5.0.0 — always
// calls hcaptcha.execute() as soon as the widget loads; with prewarm
// it renders the checkbox but silently drops the token when the user
// taps it (its executeRequested flag is only set by execute(), which
// the app never calls for a checkbox). No prop makes it a plain
// tap-the-checkbox widget, so it cannot do what this login screen
// needs.
const buildCaptchaHtml = (siteKey) => `<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="ie=edge">
<script>
${hCaptchaLoaderInlineScript}
</script>
<script>
  // Render-only. Nothing here calls hcaptcha.execute().
  try { window.ReactNativeWebView.postMessage('page-loaded'); } catch (e) {}
  var hcaptchaWidgetId = null;
  var onCaptchaLoad = function() {
    try {
      hcaptchaWidgetId = hcaptcha.render('hcaptcha-container', {
        sitekey: ${JSON.stringify(siteKey)},
        size: 'normal',
        theme: 'light',
        callback: function(token) { window.ReactNativeWebView.postMessage(token); },
        'expired-callback': function() { window.ReactNativeWebView.postMessage('expired'); },
        'chalexpired-callback': function() { window.ReactNativeWebView.postMessage('expired'); },
        'error-callback': function() { window.ReactNativeWebView.postMessage('error'); },
        'open-callback': function() { window.ReactNativeWebView.postMessage('open'); },
        'close-callback': function() { window.ReactNativeWebView.postMessage('challenge-closed'); }
      });
      // render() can return before the iframe is inserted. Poll briefly
      // for it; report 'rendered' when it appears, 'render-empty' if
      // it never does, instead of a blank box.
      var attempts = 0;
      var renderCheck = setInterval(function() {
        var container = document.getElementById('hcaptcha-container');
        if (container && container.querySelector('iframe')) {
          clearInterval(renderCheck);
          window.ReactNativeWebView.postMessage('rendered');
        } else if (++attempts >= 20) {
          clearInterval(renderCheck);
          window.ReactNativeWebView.postMessage('render-empty');
        }
      }, 200);
    } catch (e) {
      window.ReactNativeWebView.postMessage('error');
    }
  };
  // If the API script itself never loads, fail loudly after 15s.
  setTimeout(function() {
    if (!window.hcaptcha) {
      window.ReactNativeWebView.postMessage('error');
    }
  }, 15000);
  if (typeof window.hCaptchaLoader === 'function') {
    window.hCaptchaLoader({
      scriptSource: 'https://hcaptcha.com/1/api.js',
      render: 'explicit',
      host: ${JSON.stringify(siteKey + '.react-native.hcaptcha.com')}
    }).then(onCaptchaLoad).catch(function() {
      window.ReactNativeWebView.postMessage('error');
    });
  } else {
    window.ReactNativeWebView.postMessage('error');
  }
</script>
</head>
<body>
<div id="hcaptcha-container"></div>
</body>
</html>`;

export default function LoginScreen() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isCheckingSession, setIsCheckingSession] = useState(true);
  const [isGoogleBusy, setIsGoogleBusy] = useState(false);
  const [isFacebookBusy, setIsFacebookBusy] = useState(false);
  const [isXBusy, setIsXBusy] = useState(false);
  // hCaptcha (issue #101): after 5 failed logins the backend answers the
  // login with captcha_required. captchaSiteKey holds the site key fetched
  // from the backend for the widget; captchaPending tracks a challenge
  // currently on screen so the Sign In button stays disabled meanwhile.
  const [captchaSiteKey, setCaptchaSiteKey] = useState(null);
  const [captchaPending, setCaptchaPending] = useState(false);
  // Bumps to remount the CAPTCHA WebView with a fresh checkbox (used
  // when a token expires before it is used).
  const [captchaKey, setCaptchaKey] = useState(0);
  // True while the checkbox is still loading (the native "Loading
  // CAPTCHA…" line shows over the WebView until the page reports
  // 'rendered'). captchaRenderedRef is the same fact as a ref, so the
  // timeout below can read it without a stale closure.
  const [captchaLoading, setCaptchaLoading] = useState(true);
  const captchaRenderedRef = useRef(false);
  // The WebView's source, memoised per site key: rebuilding the HTML
  // string on every render would hand the WebView a new source object
  // and make it reload the page (wiping a rendered checkbox) whenever
  // any state changes, e.g. when 'rendered' hides the loading line.
  const captchaSource = useMemo(
    () => (captchaSiteKey ? { html: buildCaptchaHtml(captchaSiteKey), baseUrl: 'https://hcaptcha.com' } : null),
    [captchaSiteKey]
  );

  // If the CAPTCHA WebView never reports back, fail loudly instead of
  // a silent blank box. The page itself posts 'error'/'render-empty'
  // within 15s when its JS runs; this timer is the backup for when
  // the page's JS never runs at all. It restarts whenever the overlay
  // opens or the checkbox remounts (token expired), and only fires
  // while the overlay is open and no 'rendered' arrived.
  useEffect(() => {
    if (!captchaSiteKey) {
      return undefined;
    }
    captchaRenderedRef.current = false;
    setCaptchaLoading(true);
    const timerId = setTimeout(() => {
      if (!captchaRenderedRef.current) {
        setCaptchaSiteKey(null);
        setCaptchaPending(false);
        showAlert('CAPTCHA Failed', 'The CAPTCHA could not be displayed. Please check your connection and try again.');
      }
    }, 20000);
    return () => clearTimeout(timerId);
  }, [captchaSiteKey, captchaKey]);

  // Google Sign-In request (ID token flow: the token goes to our backend,
  // which verifies it with Google and returns the app's own JWT).
  // Platform client IDs are optional: when left as placeholders, the web
  // client ID is used on every platform.
  const androidClientId = filledIn(GOOGLE_ANDROID_CLIENT_ID) || GOOGLE_WEB_CLIENT_ID;
  const iosClientId = filledIn(GOOGLE_IOS_CLIENT_ID) || GOOGLE_WEB_CLIENT_ID;
  const [gRequest, gResponse, gPromptAsync] = Google.useIdTokenAuthRequest({
    webClientId: GOOGLE_WEB_CLIENT_ID,
    androidClientId,
    iosClientId,
    // Explicit redirect URI. For Android OAuth clients, Google only accepts the
    // app's package name as the custom scheme (one slash): com.jtap.app:/oauthredirect.
    // Verified against Google's servers; other forms (jtap://...) are rejected
    // with Error 400. The manifest already registers the com.jtap.app scheme.
    redirectUri: Platform.OS === 'android' ? 'com.jtap.app:/oauthredirect' : undefined,
  });

  // Facebook Sign-In request (OAuth access token flow; the token goes to our
  // backend, which verifies it with Facebook's Graph API).
  const [fbRequest, fbResponse, fbPromptAsync] = Facebook.useAuthRequest({
    clientId: FB_APP_ID,
    scopes: ['public_profile', 'email'],
    redirectUri: 'com.jtap.app://oauthredirect',
  });

  // X Sign-In request (OAuth 2.0 Authorization Code Flow with PKCE; the
  // authorization code is exchanged for an access token on-device, which goes
  // to our backend for verification with the X API).
  const [xRequest, xResponse, xPromptAsync] = useAuthRequest(
    {
      clientId: X_CLIENT_ID,
      scopes: ['tweet.read', 'users.read'],
      redirectUri: X_REDIRECT_URI,
      usePKCE: true,
    },
    {
      authorizationEndpoint: X_AUTHORIZATION_ENDPOINT,
      tokenEndpoint: X_TOKEN_ENDPOINT,
    }
  );

  // Check if user is already logged in on app startup
  useEffect(() => {
    const checkSession = async () => {
      try {
        const storedUserId = await AsyncStorage.getItem('userId');
        const storedToken = await AsyncStorage.getItem('userToken');
        if (storedUserId && storedToken) {
          router.replace('/(tabs)/profile');
        }
      } catch (error) {
        console.error("Session check error:", error);
      } finally {
        setIsCheckingSession(false);
      }
    };
    checkSession();
  }, []);

  // Handle the result of the Google sign-in browser flow
  useEffect(() => {
    if (gResponse?.type === 'success') {
      const idToken = gResponse.params.id_token;
      handleGoogleLogin(idToken);
    } else if (gResponse?.type === 'error') {
      showAlert('Google Sign-In', 'Google sign-in failed. Please try again.');
    }
  }, [gResponse]);

  // Handle the result of the Facebook sign-in browser flow
  useEffect(() => {
    if (fbResponse?.type === 'success') {
      const accessToken = fbResponse.params.access_token;
      handleFacebookLogin(accessToken);
    } else if (fbResponse?.type === 'error') {
      showAlert('Facebook Sign-In', 'Facebook sign-in failed. Please try again.');
    }
  }, [fbResponse]);

  // Handle the result of the X sign-in browser flow (exchange code for token)
  useEffect(() => {
    const finishXLogin = async () => {
      if (xResponse?.type === 'success') {
        const { code } = xResponse.params;
        try {
          const tokenResult = await exchangeCodeAsync(
            {
              clientId: X_CLIENT_ID,
              code,
              redirectUri: X_REDIRECT_URI,
              extraParams: { code_verifier: xRequest?.codeVerifier },
            },
            { tokenEndpoint: X_TOKEN_ENDPOINT }
          );
          handleXLogin(tokenResult.accessToken);
        } catch (e) {
          console.error('X token exchange error:', e);
          showAlert('X Sign-In', 'Could not complete X sign-in. Please try again.');
          setIsXBusy(false);
        }
      } else if (xResponse?.type === 'error') {
        showAlert('X Sign-In', 'X sign-in failed. Please try again.');
        setIsXBusy(false);
      }
    };
    finishXLogin();
  }, [xResponse]);

  // One login attempt. captchaToken is only sent after the user passes
  // the hCaptcha challenge (the backend asks for it with captcha_required
  // after 5 failed logins for the account or this device's IP).
  const attemptLogin = async (captchaToken) => {
    const normalizedEmail = email.trim().toLowerCase();

    try {
      const response = await fetch(`${API_URL}/login`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true'
        },
        body: JSON.stringify({
          email: normalizedEmail,
          password: password,
          ...(captchaToken ? { captcha_token: captchaToken } : {}),
        }),
      });

      const data = await response.json();

      if (response.ok) {
        await saveSession(data.id, data.access_token);
        router.replace('/(tabs)/profile');
        return;
      }

      const detail = data.detail;
      if (detail && typeof detail === 'object' && detail.captcha_required) {
        // Too many failed logins: fetch the site key and show the challenge.
        try {
          const keyResponse = await fetch(`${API_URL}/auth/captcha/site-key`, {
            headers: { 'ngrok-skip-browser-warning': 'true' },
          });
          const keyData = await keyResponse.json();
          if (keyResponse.ok && keyData.site_key) {
            setCaptchaSiteKey(keyData.site_key);
            setCaptchaPending(true);
          } else {
            // Surface the server's own reason when it has one, instead
            // of silently leaving the challenge hidden.
            const reason = (typeof keyData?.detail === 'string' && keyData.detail)
              || 'Too many failed login attempts, and CAPTCHA is not set up on the server yet. Please try again later.';
            showAlert('CAPTCHA Required', reason);
          }
        } catch (keyError) {
          console.error('Failed to fetch CAPTCHA site key:', keyError);
          showAlert('Login Failed', 'Too many failed login attempts. Please try again later.');
        }
        return;
      }

      showAlert('Login Failed', (typeof detail === 'string' && detail) || detail?.message || 'Invalid email or password.');
    } catch (error) {
      console.error('Network error:', error);
      showAlert('Connection Error', 'Failed to connect to the server. Please check your network and try again.');
    }
  };

  const handleLogin = async () => {
    if (!email || !password) {
      showAlert('Missing Fields', 'Please enter your email and password.');
      return;
    }

    setIsSubmitting(true);
    try {
      await attemptLogin(null);
    } finally {
      setIsSubmitting(false);
    }
  };


  // hCaptcha checkbox result. The WebView posts the token string once
  // the user taps the checkbox and passes, or one of the lifecycle
  // words: 'page-loaded' (the page's JS is running),
  // 'rendered' (the widget painted and the checkbox is on screen),
  // 'open' (the challenge opened), 'challenge-closed'/'cancel'
  // (the user dismissed it), 'expired' (the token went stale before it
  // was used), 'error' (the widget failed to load), 'render-empty'
  // (the widget rendered nothing). A token is a long
  // string, so anything over 30 chars that is not a lifecycle word is
  // treated as a token and sent straight back to the backend as the
  // login's captcha_token.
  const handleCaptchaMessage = (event) => {
    const data = event?.nativeEvent?.data;
    if (!data || typeof data !== 'string') {
      return;
    }
    if (data === 'page-loaded') {
      // The page's JS is running; the loader/render messages below
      // will say whether the widget painted. Nothing to show yet.
      return;
    }
    if (data === 'rendered') {
      // The widget painted. Hide the loading line; the checkbox is
      // on screen waiting for a tap.
      captchaRenderedRef.current = true;
      setCaptchaLoading(false);
      return;
    }
    if (data === 'open') {
      return;
    }
    if (data === 'challenge-closed' || data === 'cancel') {
      setCaptchaSiteKey(null);
      setCaptchaPending(false);
      return;
    }
    if (data === 'expired') {
      // Token went stale before it was used; reload a fresh checkbox so
      // the user can tap it again. The overlay stays open.
      setCaptchaKey((k) => k + 1);
      return;
    }
    if (data === 'render-empty') {
      setCaptchaSiteKey(null);
      setCaptchaPending(false);
      showAlert('CAPTCHA Failed', 'The CAPTCHA could not be displayed. Please check your connection and try again.');
      return;
    }
    if (data === 'error') {
      setCaptchaSiteKey(null);
      setCaptchaPending(false);
      showAlert('CAPTCHA Failed', 'Could not verify you are human. Please try again.');
      return;
    }
    if (data.length > 30) {
      const token = data;
      setCaptchaSiteKey(null);
      setCaptchaPending(false);
      setIsSubmitting(true);
      attemptLogin(token).finally(() => setIsSubmitting(false));
      return;
    }
    // Unknown short message: ignore.
  };

  // User tapped Cancel on the CAPTCHA overlay.
  const handleCaptchaCancel = () => {
    setCaptchaSiteKey(null);
    setCaptchaPending(false);
  };

  const handleGooglePress = async () => {
    if (!googleConfigured()) {
      showAlert(
        'Not Configured',
        'Google sign-in needs your client IDs first. Open googleConfig.js and paste them in.'
      );
      return;
    }
    setIsGoogleBusy(true);
    try {
      await gPromptAsync();
    } finally {
      setIsGoogleBusy(false);
    }
  };

  const handleGoogleLogin = async (idToken) => {
    try {
      const response = await fetch(`${API_URL}/auth/google`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true'
        },
        body: JSON.stringify({ id_token: idToken }),
      });

      const data = await response.json();

      if (response.ok) {
        await saveSession(data.id, data.access_token);
        router.replace('/(tabs)/profile');
      } else {
        showAlert("Google Sign-In Failed", data.detail || "Could not sign you in with Google.");
      }
    } catch (error) {
      console.error("Google login network error:", error);
      showAlert("Connection Error", "Failed to connect to the server. Please check your network and try again.");
    }
  };

  const handleFacebookPress = async () => {
    if (!facebookConfigured()) {
      showAlert(
        'Not Configured',
        'Facebook sign-in needs your App ID first. Open facebookConfig.js and paste it in.'
      );
      return;
    }
    setIsFacebookBusy(true);
    try {
      await fbPromptAsync();
    } finally {
      setIsFacebookBusy(false);
    }
  };

  const handleFacebookLogin = async (accessToken) => {
    try {
      const response = await fetch(`${API_URL}/auth/facebook`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true'
        },
        body: JSON.stringify({ access_token: accessToken }),
      });

      const data = await response.json();

      if (response.ok) {
        await saveSession(data.id, data.access_token);
        router.replace('/(tabs)/profile');
      } else {
        showAlert("Facebook Sign-In Failed", data.detail || "Could not sign you in with Facebook.");
      }
    } catch (error) {
      console.error("Facebook login network error:", error);
      showAlert("Connection Error", "Failed to connect to the server. Please check your network and try again.");
    }
  };

  const handleXPress = async () => {
    if (!xConfigured()) {
      showAlert(
        'Not Configured',
        'X sign-in needs your Client ID first. Open xConfig.js and paste it in.'
      );
      return;
    }
    setIsXBusy(true);
    try {
      await xPromptAsync();
    } catch (e) {
      console.error('X prompt error:', e);
      setIsXBusy(false);
    }
    // Note: setIsXBusy(false) for the success path happens in finishXLogin's
    // follow-ups; the busy flag is cleared on error above and in handleXLogin.
  };

  const handleXLogin = async (accessToken) => {
    try {
      const response = await fetch(`${API_URL}/auth/x`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true'
        },
        body: JSON.stringify({ access_token: accessToken }),
      });

      const data = await response.json();

      if (response.ok) {
        await saveSession(data.id, data.access_token);
        router.replace('/(tabs)/profile');
      } else {
        showAlert("X Sign-In Failed", data.detail || "Could not sign you in with X.");
      }
    } catch (error) {
      console.error("X login network error:", error);
      showAlert("Connection Error", "Failed to connect to the server. Please check your network and try again.");
    } finally {
      setIsXBusy(false);
    }
  };

  if (isCheckingSession) {
    return (
      <View style={styles.loadingContainer}>
        <ActivityIndicator size="large" color="#d4af37" />
      </View>
    );
  }

  const googleDisabled = !gRequest || isGoogleBusy;

  return (
    <SafeAreaView style={styles.safeArea}>
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        style={styles.container}
      >
        <View style={styles.content}>
          <View style={styles.header}>
            <Image source={require('../assets/icon.png')} style={styles.logo} />
            <Text style={styles.title}>Jtap</Text>
            <Text style={styles.subtitle}>Sign in to locate nearby rigs & trails</Text>
          </View>

          <View style={styles.form}>
            <Text style={styles.label}>Email Address</Text>
            <TextInput
              style={styles.input}
              placeholder="name@example.com"
              placeholderTextColor="#8e8e93"
              value={email}
              onChangeText={setEmail}
              autoCapitalize="none"
              keyboardType="email-address"
            />

            <Text style={styles.label}>Password</Text>
            <TextInput
              style={styles.input}
              placeholder="Enter your password"
              placeholderTextColor="#8e8e93"
              value={password}
              onChangeText={setPassword}
              secureTextEntry
            />

            <TouchableOpacity
              style={[styles.loginButton, (isSubmitting || captchaPending) && styles.loginButtonDisabled]}
              onPress={handleLogin}
              disabled={isSubmitting || captchaPending}
            >
              {isSubmitting ? (
                <ActivityIndicator color="#ffffff" />
              ) : (
                <Text style={styles.loginButtonText}>Sign In</Text>
              )}
            </TouchableOpacity>

            {captchaPending && (
              <Text style={styles.captchaNote}>
                Too many failed attempts — complete the CAPTCHA below to sign in.
              </Text>
            )}

            <View style={styles.forgotRow}>
              <TouchableOpacity onPress={() => router.push('/forgot-password')}>
                <Text style={styles.forgotText}>Forgot password?</Text>
              </TouchableOpacity>
            </View>

            <View style={styles.divider}>
              <View style={styles.dividerLine} />
              <Text style={styles.dividerText}>or</Text>
              <View style={styles.dividerLine} />
            </View>

            <TouchableOpacity
              style={[styles.googleButton, googleDisabled && styles.googleButtonDisabled]}
              onPress={handleGooglePress}
              disabled={googleDisabled}
            >
              {isGoogleBusy ? (
                <ActivityIndicator color="#1a1a1a" />
              ) : (
                <>
                  <Image
                    source={require('../assets/google-g.png')}
                    style={styles.googleIcon}
                  />
                  <Text style={styles.googleButtonText}>Continue with Google</Text>
                </>
              )}
            </TouchableOpacity>

            <TouchableOpacity
              style={[styles.facebookButton, (!fbRequest || isFacebookBusy) && styles.googleButtonDisabled]}
              onPress={handleFacebookPress}
              disabled={!fbRequest || isFacebookBusy}
            >
              {isFacebookBusy ? (
                <ActivityIndicator color="#ffffff" />
              ) : (
                <Text style={styles.facebookButtonText}>Continue with Facebook</Text>
              )}
            </TouchableOpacity>

            <TouchableOpacity
              style={[styles.xButton, (!xRequest || isXBusy) && styles.googleButtonDisabled]}
              onPress={handleXPress}
              disabled={!xRequest || isXBusy}
            >
              {isXBusy ? (
                <ActivityIndicator color="#ffffff" />
              ) : (
                <Text style={styles.xButtonText}>Continue with X</Text>
              )}
            </TouchableOpacity>
          </View>

          <View style={styles.footer}>
            <Text style={styles.footerText}>Don't have an account? </Text>
            <TouchableOpacity onPress={() => router.push('/signup')}>
              <Text style={styles.signupText}>Sign Up</Text>
            </TouchableOpacity>
          </View>
        </View>

        {captchaSiteKey && (
          <View style={styles.captchaOverlay}>
            <View style={styles.captchaBox}>
              <Text style={styles.captchaTitle}>Verify you're human</Text>
              <Text style={styles.captchaSubtitle}>Tap the checkbox below to continue signing in.</Text>
              <View style={styles.captchaWebviewContainer}>
                <WebView
                  key={captchaKey}
                  style={styles.captchaWebview}
                  source={captchaSource}
                  onMessage={handleCaptchaMessage}
                  onError={() => {
                    setCaptchaSiteKey(null);
                    setCaptchaPending(false);
                    showAlert('CAPTCHA Failed', 'Could not load the CAPTCHA. Please try again.');
                  }}
                  javaScriptEnabled
                  injectedJavaScript={patchPostMessageJsCode}
                  automaticallyAdjustContentInsets
                  originWhitelist={['*']}
                  mixedContentMode="always"
                  scrollEnabled={false}
                />
                {captchaLoading && (
                  <View style={styles.captchaLoadingOverlay}>
                    <Text style={styles.captchaLoadingText}>Loading CAPTCHA…</Text>
                  </View>
                )}
              </View>
              <TouchableOpacity onPress={handleCaptchaCancel}>
                <Text style={styles.captchaCancel}>Cancel</Text>
              </TouchableOpacity>
            </View>
          </View>
        )}
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: '#121212',
  },
  loadingContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: '#121212',
  },
  container: {
    flex: 1,
  },
  content: {
    flex: 1,
    justifyContent: 'center',
    paddingHorizontal: 24,
  },
  header: {
    alignItems: 'center',
    marginBottom: 32,
  },
  logo: {
    width: 110,
    height: 110,
    borderRadius: 24,
    marginBottom: 14,
  },
  title: {
    fontSize: 36,
    fontWeight: '800',
    color: '#ffffff',
    letterSpacing: 1.5,
  },
  subtitle: {
    fontSize: 14,
    color: '#a0a0a0',
    marginTop: 6,
    textAlign: 'center',
  },
  form: {
    width: '100%',
  },
  label: {
    fontSize: 13,
    fontWeight: '600',
    color: '#d1d1d6',
    marginBottom: 6,
    marginTop: 12,
  },
  input: {
    backgroundColor: '#1e1e1e',
    borderWidth: 1,
    borderColor: '#333333',
    borderRadius: 8,
    paddingHorizontal: 16,
    paddingVertical: 12,
    fontSize: 16,
    color: '#ffffff',
  },
  loginButton: {
    backgroundColor: '#d4af37',
    paddingVertical: 14,
    borderRadius: 8,
    alignItems: 'center',
    marginTop: 24,
  },
  loginButtonDisabled: {
    backgroundColor: '#5c4a12',
    opacity: 0.7,
  },
  loginButtonText: {
    color: '#121212',
    fontSize: 16,
    fontWeight: '700',
  },
  captchaNote: {
    color: '#d4af37',
    fontSize: 13,
    textAlign: 'center',
    marginTop: 12,
  },
  // The hCaptcha checkbox is 303x78 at normal size. The container View
  // gives the WebView its size (the library's Hcaptcha does the same:
  // a flex:1 container holding a WebView that fills it); a bare
  // WebView with an explicit size inside this box did not paint on
  // the device. The loading line is native and sits over the WebView
  // until the page reports 'rendered'.
  captchaWebviewContainer: {
    width: 303,
    height: 78,
  },
  captchaWebview: {
    flex: 1,
    backgroundColor: 'transparent',
  },
  captchaLoadingOverlay: {
    ...StyleSheet.absoluteFillObject,
    backgroundColor: '#1e1e1e',
    justifyContent: 'center',
    alignItems: 'center',
  },
  captchaLoadingText: {
    color: '#a0a0a0',
    fontSize: 13,
    textAlign: 'center',
  },
  captchaOverlay: {
    ...StyleSheet.absoluteFillObject,
    backgroundColor: 'rgba(0, 0, 0, 0.65)',
    justifyContent: 'center',
    alignItems: 'center',
    zIndex: 10,
  },
  captchaBox: {
    backgroundColor: '#1e1e1e',
    borderRadius: 12,
    padding: 20,
    alignItems: 'center',
    width: '88%',
    maxWidth: 360,
  },
  captchaTitle: {
    color: '#ffffff',
    fontSize: 18,
    fontWeight: '700',
    marginBottom: 6,
    textAlign: 'center',
  },
  captchaSubtitle: {
    color: '#a0a0a0',
    fontSize: 13,
    marginBottom: 16,
    textAlign: 'center',
  },
  captchaCancel: {
    color: '#d4af37',
    fontSize: 14,
    fontWeight: '600',
    marginTop: 16,
  },
  forgotRow: {
    alignItems: 'center',
    marginTop: 14,
  },
  forgotText: {
    color: '#d4af37',
    fontSize: 14,
    fontWeight: '600',
  },
  divider: {
    flexDirection: 'row',
    alignItems: 'center',
    marginVertical: 18,
  },
  dividerLine: {
    flex: 1,
    height: 1,
    backgroundColor: '#333333',
  },
  dividerText: {
    color: '#8e8e93',
    fontSize: 13,
    marginHorizontal: 12,
  },
  googleButton: {
    backgroundColor: '#ffffff',
    paddingVertical: 13,
    borderRadius: 8,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
  },
  googleButtonDisabled: {
    opacity: 0.6,
  },
  googleIcon: {
    width: 20,
    height: 20,
    marginRight: 10,
  },
  googleButtonText: {
    color: '#1a1a1a',
    fontSize: 16,
    fontWeight: '600',
  },
  facebookButton: {
    backgroundColor: '#1877F2',
    paddingVertical: 13,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 12,
  },
  facebookButtonText: {
    color: '#ffffff',
    fontSize: 16,
    fontWeight: '600',
  },
  xButton: {
    backgroundColor: '#000000',
    paddingVertical: 13,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 12,
    borderWidth: 1,
    borderColor: '#333333',
  },
  xButtonText: {
    color: '#ffffff',
    fontSize: 16,
    fontWeight: '600',
  },
  footer: {
    flexDirection: 'row',
    justifyContent: 'center',
    marginTop: 28,
  },
  footerText: {
    color: '#8e8e93',
    fontSize: 14,
  },
  signupText: {
    color: '#d4af37',
    fontSize: 14,
    fontWeight: '600',
  },
});
