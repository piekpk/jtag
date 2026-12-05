import React, { useState } from 'react';
import {
  Keyboard,
  StyleSheet,
  Text,
  View,
  TextInput,
  TouchableOpacity,
  KeyboardAvoidingView,
  Platform,
  SafeAreaView,
  ActivityIndicator,
} from 'react-native';
import { router } from 'expo-router';
import { showAlert } from './themedAlert.js';
import { API_URL } from './config.js';
import { getAuthHeaders } from './auth.js';

// Forgot password screen (issue #99). Three steps: enter the account
// email to have a 6-digit reset code emailed, enter the code, then enter
// a new password (twice). Reuses the Day 1 verification PIN system
// (purpose="reset"), so the code expires after 15 minutes and only works
// for resetting. The code is verified against the backend at the code
// step (POST /auth/password-reset/verify-code), so a wrong code is
// rejected there and never reaches the password step; confirm still
// re-checks the code when the new password is submitted. Reached from
// the "Forgot password?" link on the login screen.
export default function ForgotPasswordScreen() {
  const [step, setStep] = useState<'email' | 'code' | 'password'>('email');
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [isVerifying, setIsVerifying] = useState(false);
  const [isResetting, setIsResetting] = useState(false);

  // Leave the password step for the code step. The typed passwords are
  // cleared first so the fields always mount empty and masked.
  const goToCodeStep = () => {
    setNewPassword('');
    setConfirmPassword('');
    setStep('code');
  };

  const requestCode = async () => {
    const trimmedEmail = email.trim().toLowerCase();
    if (!trimmedEmail) {
      showAlert('Missing Email', 'Enter the email address for your account.');
      return;
    }
    setIsSending(true);
    try {
      const response = await fetch(`${API_URL}/auth/password-reset/request`, {
        method: 'POST',
        headers: await getAuthHeaders(),
        body: JSON.stringify({ email: trimmedEmail }),
      });
      const data = await response.json();
      if (response.ok) {
        // The server always reports success here, even when no account
        // exists for the email — it never says which it was.
        showAlert('Code Sent', 'If an account exists for this email, a 6-digit reset code is on its way. It expires in 15 minutes.');
        setEmail(trimmedEmail);
        setStep('code');
      } else {
        showAlert('Could Not Send Code', data.detail || 'Please try again.');
      }
    } catch (error) {
      console.error('Request reset code network error:', error);
      showAlert('Connection Error', 'Failed to connect to the server. Please check your network and try again.');
    } finally {
      setIsSending(false);
    }
  };

  // Step 2 (code): the code is checked against the backend here
  // (POST /auth/password-reset/verify-code), which only verifies it —
  // it does not consume the code or change the password. A wrong code
  // is rejected on this screen and never reaches the password step.
  const verifyCode = async () => {
    const trimmedCode = code.trim();
    if (trimmedCode.length !== 6) {
      showAlert('Invalid Code', 'Enter the 6-digit code from the email.');
      return;
    }
    setIsVerifying(true);
    try {
      const response = await fetch(`${API_URL}/auth/password-reset/verify-code`, {
        method: 'POST',
        headers: await getAuthHeaders(),
        body: JSON.stringify({ email: email.trim().toLowerCase(), code: trimmedCode }),
      });
      const data = await response.json();
      if (response.ok) {
        // Dismiss the keyboard BEFORE showing the password step. The
        // code field's keyboard is open when the code is verified, and
        // on Android the password fields must mount unfocused: if the
        // first password field gains focus while the keyboard is
        // already up, the input method connects before the native
        // EditText has the password input type applied, so it opens
        // in plain-text mode (with suggestions) and the typed text
        // stays unmasked — while a field tapped later masks normally.
        // Dismissing first guarantees the keyboard is created fresh
        // when the user taps a password field, after secureTextEntry
        // is already applied to the native view.
        Keyboard.dismiss();
        setStep('password');
      } else {
        showAlert('Invalid Code', data.detail || 'That code did not work. Please try again.');
      }
    } catch (error) {
      console.error('Verify reset code network error:', error);
      showAlert('Connection Error', 'Failed to connect to the server. Please check your network and try again.');
    } finally {
      setIsVerifying(false);
    }
  };

  const handleReset = async () => {
    const trimmedCode = code.trim();
    if (trimmedCode.length !== 6) {
      showAlert('Invalid Code', 'Enter the 6-digit code from the email.');
      setStep('code');
      return;
    }
    if (!newPassword) {
      showAlert('Missing Password', 'Enter a new password.');
      return;
    }
    if (newPassword !== confirmPassword) {
      showAlert('Password Mismatch', 'The new passwords do not match.');
      return;
    }

    setIsResetting(true);
    try {
      const response = await fetch(`${API_URL}/auth/password-reset/confirm`, {
        method: 'POST',
        headers: await getAuthHeaders(),
        body: JSON.stringify({ email: email.trim().toLowerCase(), code: trimmedCode, new_password: newPassword }),
      });

      const data = await response.json();

      if (response.ok) {
        showAlert('Password Reset', 'Your password has been reset. Sign in with your new password.');
        router.replace('/');
      } else {
        // A bad/expired code is the usual failure: send the user back to
        // the code step so they can re-enter it (or resend a fresh one).
        // (The code was already checked at the code step, so this only
        // happens if it expired between the two steps.)
        const detail = data.detail || 'That code did not work.';
        showAlert('Reset Failed', detail);
        if (/code/i.test(detail)) {
          setCode('');
          goToCodeStep();
        }
      }
    } catch (error) {
      console.error('Reset password network error:', error);
      showAlert('Connection Error', 'Failed to connect to the server. Please check your network and try again.');
    } finally {
      setIsResetting(false);
    }
  };

  return (
    <SafeAreaView style={styles.safeArea}>
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        style={styles.container}
      >
        <View style={styles.content}>
          <View style={styles.header}>
            <Text style={styles.title}>Reset Password</Text>
            <Text style={styles.subtitle}>
              {step === 'email'
                ? 'Enter the email for your account and we will send you a 6-digit reset code.'
                : step === 'code'
                  ? `We sent a 6-digit code to ${email}. Enter it below — it expires in 15 minutes.`
                  : 'Enter your new password below.'}
            </Text>
          </View>

          {step === 'email' ? (
            <View style={styles.form}>
              <Text style={styles.label}>Email Address</Text>
              <TextInput
                style={styles.input}
                placeholder="name@example.com"
                placeholderTextColor="#8e8e93"
                value={email}
                onChangeText={setEmail}
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="email-address"
              />

              <TouchableOpacity
                style={[styles.actionButton, isSending && styles.actionButtonDisabled]}
                onPress={requestCode}
                disabled={isSending}
              >
                {isSending ? (
                  <ActivityIndicator color="#121212" />
                ) : (
                  <Text style={styles.actionButtonText}>Send Reset Code</Text>
                )}
              </TouchableOpacity>
            </View>
          ) : step === 'code' ? (
            <View style={styles.form}>
              <Text style={styles.label}>Reset Code</Text>
              <TextInput
                style={styles.codeInput}
                placeholder="123456"
                placeholderTextColor="#8e8e93"
                value={code}
                onChangeText={setCode}
                autoCapitalize="none"
                autoCorrect={false}
                keyboardType="number-pad"
                maxLength={6}
              />

              <TouchableOpacity
                style={[styles.actionButton, isVerifying && styles.actionButtonDisabled]}
                onPress={verifyCode}
                disabled={isVerifying}
              >
                {isVerifying ? (
                  <ActivityIndicator color="#121212" />
                ) : (
                  <Text style={styles.actionButtonText}>Verify Code</Text>
                )}
              </TouchableOpacity>

              <TouchableOpacity
                style={styles.resendButton}
                onPress={requestCode}
                disabled={isSending}
              >
                {isSending ? (
                  <ActivityIndicator color="#d4af37" />
                ) : (
                  <Text style={styles.resendButtonText}>Resend code</Text>
                )}
              </TouchableOpacity>
            </View>
          ) : (
            <View style={styles.form}>
              <Text style={styles.label}>New Password</Text>
              <TextInput
                // Stable key: the password fields must be fresh native
                // views, never a recycled copy of the code step's
                // number-pad field. A recycled native EditText can keep
                // its old (plain-text) input type when the field gains
                // focus, so the typed password shows unmasked. With a
                // keyed fresh mount, secureTextEntry is applied to the
                // native view before any text exists or focus arrives.
                key="reset-new-password"
                style={styles.input}
                placeholder="Enter your new password"
                placeholderTextColor="#8e8e93"
                value={newPassword}
                onChangeText={setNewPassword}
                secureTextEntry
                autoCapitalize="none"
                autoCorrect={false}
                textContentType="newPassword"
              />

              <Text style={styles.label}>Confirm New Password</Text>
              <TextInput
                key="reset-confirm-password"
                style={styles.input}
                placeholder="Re-enter your new password"
                placeholderTextColor="#8e8e93"
                value={confirmPassword}
                onChangeText={setConfirmPassword}
                secureTextEntry
                autoCapitalize="none"
                autoCorrect={false}
                textContentType="newPassword"
              />

              <TouchableOpacity
                style={[styles.actionButton, isResetting && styles.actionButtonDisabled]}
                onPress={handleReset}
                disabled={isResetting}
              >
                {isResetting ? (
                  <ActivityIndicator color="#121212" />
                ) : (
                  <Text style={styles.actionButtonText}>Reset Password</Text>
                )}
              </TouchableOpacity>

              <TouchableOpacity
                style={styles.resendButton}
                onPress={goToCodeStep}
              >
                <Text style={styles.resendButtonText}>Back to code</Text>
              </TouchableOpacity>
            </View>
          )}

          <View style={styles.footer}>
            <TouchableOpacity onPress={() => router.replace('/')}>
              <Text style={styles.backText}>Back to Sign In</Text>
            </TouchableOpacity>
          </View>
        </View>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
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
  title: {
    fontSize: 32,
    fontWeight: '800',
    color: '#ffffff',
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
  codeInput: {
    backgroundColor: '#1e1e1e',
    borderWidth: 1,
    borderColor: '#333333',
    borderRadius: 8,
    paddingHorizontal: 16,
    paddingVertical: 12,
    fontSize: 24,
    letterSpacing: 8,
    textAlign: 'center',
    color: '#ffffff',
  },
  actionButton: {
    backgroundColor: '#d4af37',
    paddingVertical: 14,
    borderRadius: 8,
    alignItems: 'center',
    marginTop: 24,
  },
  actionButtonDisabled: {
    backgroundColor: '#5c4a12',
    opacity: 0.7,
  },
  actionButtonText: {
    color: '#121212',
    fontSize: 16,
    fontWeight: '700',
  },
  resendButton: {
    paddingVertical: 14,
    borderRadius: 8,
    alignItems: 'center',
    marginTop: 12,
  },
  resendButtonText: {
    color: '#d4af37',
    fontSize: 14,
    fontWeight: '600',
  },
  footer: {
    flexDirection: 'row',
    justifyContent: 'center',
    marginTop: 28,
  },
  backText: {
    color: '#8e8e93',
    fontSize: 14,
  },
});
