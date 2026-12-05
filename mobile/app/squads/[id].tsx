import React, { useState, useEffect, useCallback } from 'react';
import {
  View, Text, StyleSheet, FlatList, TouchableOpacity, Image,
  ActivityIndicator, SafeAreaView, TextInput,
} from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { API_URL } from '../config.js';
import { getAuthHeaders } from '../auth.js';
import { showAlert } from '../themedAlert.js';

// Same image-URL helper as Browse: rewrite stale local IPs, prefix
// relative upload paths with the API base.
const getImageUrl = (imagePath: string) => {
  if (!imagePath) return null;

  if (imagePath.includes('http://192.168.')) {
    return imagePath.replace(/http:\/\/192\.168\.\d+\.\d+:\d+/, API_URL);
  }

  if (imagePath.startsWith('http')) return imagePath;
  return `${API_URL}/${imagePath.startsWith('/') ? imagePath.slice(1) : imagePath}`;
};

// Squad profile screen (S4.2, #49): header + member grid from
// GET /squads/{id} (S4.1, #48). A private squad the caller doesn't
// belong to answers 403 with no member data, so the screen shows
// its locked state. Join/Leave actions (S2.2, #45) use the #44
// membership endpoints and refresh this screen's data afterwards.
export default function SquadProfileScreen() {
  const { id } = useLocalSearchParams();
  const router = useRouter();
  const [squad, setSquad] = useState(null);
  const [status, setStatus] = useState('loading'); // loading | ok | locked | notfound | error
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isActing, setIsActing] = useState(false);
  const [actionError, setActionError] = useState('');
  // Invite UI (S3.2, #47): members search users (the same
  // /users/search endpoint Browse uses) and invite them via
  // POST /squads/{id}/invites (S3.1, #46).
  const [showInvite, setShowInvite] = useState(false);
  const [inviteQuery, setInviteQuery] = useState('');
  const [inviteResults, setInviteResults] = useState([]);
  const [isSearching, setIsSearching] = useState(false);
  const [invitingId, setInvitingId] = useState(null);
  const [invitedIds, setInvitedIds] = useState([]);
  const [inviteError, setInviteError] = useState('');
  // Leader controls (S5.2, #51): edit form state. These controls are
  // rendered only when squad.my_role === 'leader' (see below); the
  // backend endpoints from S5.1 (#50) also enforce leader-only.
  // Squad activity feed (S6.2, #53), from GET /squads/{id}/feed
  // (S6.1, #52). Members only on the backend, so it is fetched and
  // rendered only when the caller belongs to the squad.
  const [feedEvents, setFeedEvents] = useState([]);
  const [feedLoaded, setFeedLoaded] = useState(false);
  const [feedError, setFeedError] = useState(false);
  const [showEdit, setShowEdit] = useState(false);
  const [editName, setEditName] = useState('');
  const [editDescription, setEditDescription] = useState('');
  const [editPrivate, setEditPrivate] = useState(false);

  const loadSquad = useCallback(async () => {
    // Clear the previous squad's feed before loading (Paul, #128):
    // switching squads briefly showed the old feed, and a failed
    // refetch left stale events with no indication.
    setFeedEvents([]);
    setFeedLoaded(false);
    setFeedError(false);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}`, { headers });
      if (response.status === 403) {
        setStatus('locked');
        return;
      }
      if (response.status === 404) {
        setStatus('notfound');
        return;
      }
      if (!response.ok) {
        setStatus('error');
        return;
      }
      const data = await response.json();
      setSquad(data);
      setStatus('ok');
      // Members also get the activity feed (S6.2, #53). It refetches
      // here -- inside the same load the pull-to-refresh triggers --
      // so a refresh always pulls fresh feed data from the endpoint.
      if (data.my_role) {
        try {
          const feedResponse = await fetch(
            `${API_URL}/squads/${id}/feed?limit=50`, { headers }
          );
          if (feedResponse.ok) {
            setFeedEvents(await feedResponse.json());
          } else {
            setFeedError(true);
          }
        } catch (e) {
          // Feed is best-effort: the profile still renders without it.
          setFeedError(true);
        } finally {
          setFeedLoaded(true);
        }
      }
    } catch (e) {
      setStatus('error');
    }
  }, [id]);

  useEffect(() => {
    loadSquad();
  }, [loadSquad]);

  const onRefresh = async () => {
    setIsRefreshing(true);
    await loadSquad();
    setIsRefreshing(false);
  };

  // Join/Leave (S2.2, #45). Both endpoints come from #44; after a
  // successful call the screen reloads GET /squads/{id} so the
  // member count, the caller's role, and the member grid update
  // immediately. Backend errors (e.g. the leader's "transfer
  // leadership first" 400) surface inline -- never silently.
  const handleJoin = async () => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}/join`, {
        method: 'POST',
        headers,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not join this squad. Please try again.');
        return;
      }
      await loadSquad();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const doLeave = async () => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}/leave`, {
        method: 'DELETE',
        headers,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not leave this squad. Please try again.');
        return;
      }
      await loadSquad();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const confirmLeave = () => {
    showAlert('Leave this squad?', 'You can rejoin later if the squad is public.', [
      { text: 'Cancel' },
      { text: 'Leave', onPress: doLeave },
    ]);
  };

  // Debounced user search for the invite picker, mirroring Browse:
  // /users/search needs at least 2 characters and never returns
  // emails or locations.
  useEffect(() => {
    if (!showInvite || inviteQuery.trim().length < 2) {
      setInviteResults([]);
      setIsSearching(false);
      return;
    }
    setIsSearching(true);
    const t = setTimeout(async () => {
      try {
        const headers = await getAuthHeaders();
        const response = await fetch(
          `${API_URL}/users/search?q=${encodeURIComponent(inviteQuery.trim())}`,
          { headers }
        );
        if (response.ok) {
          setInviteResults(await response.json());
        }
      } catch (e) {
        console.error('Invite user search failed:', e);
      } finally {
        setIsSearching(false);
      }
    }, 350);
    return () => clearTimeout(t);
  }, [showInvite, inviteQuery]);

  const handleInvite = async (userId) => {
    setInviteError('');
    setInvitingId(userId);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}/invites`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ user_id: userId }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setInviteError(data.detail || 'Could not send that invite. Please try again.');
        return;
      }
      setInvitedIds((prev) => [...prev, userId]);
    } catch (e) {
      setInviteError('Network error. Could not reach the server.');
    } finally {
      setInvitingId(null);
    }
  };

  const renderInviteResult = ({ item }) => {
    const alreadyMember = squad.members.some((m) => m.user_id === item.id);
    const alreadyInvited = invitedIds.includes(item.id);
    return (
      <View style={styles.inviteRow}>
        <View style={styles.inviteAvatarContainer}>
          {item.profile_picture_url ? (
            <Image
              source={{
                uri: getImageUrl(item.profile_picture_url),
                headers: {
                  'ngrok-skip-browser-warning': 'true',
                  'User-Agent': 'JtapApp/1.0',
                },
              }}
              style={styles.inviteAvatar}
            />
          ) : (
            <Text style={styles.inviteAvatarPlaceholder}>🚙</Text>
          )}
        </View>
        <Text style={styles.inviteName} numberOfLines={1}>
          {(item.settings && item.settings.ownerName) || 'Fellow Jeeper'}
        </Text>
        {alreadyMember ? (
          <Text style={styles.inviteStateText}>Member</Text>
        ) : alreadyInvited ? (
          <Text style={styles.inviteStateText}>Invited ✓</Text>
        ) : (
          <TouchableOpacity
            style={[styles.inviteSendBtn, invitingId === item.id && styles.btnDisabled]}
            onPress={() => handleInvite(item.id)}
            disabled={invitingId === item.id}
          >
            {invitingId === item.id
              ? <ActivityIndicator color="#121212" size="small" />
              : <Text style={styles.inviteSendBtnText}>Invite</Text>}
          </TouchableOpacity>
        )}
      </View>
    );
  };

  // --- Leader actions (S5.2, #51), wired to the S5.1 (#50) endpoints.
  // Each reloads the squad afterwards so roles and counts update.
  const openEdit = () => {
    setEditName(squad.name);
    setEditDescription(squad.description || '');
    setEditPrivate(!!squad.is_private);
    setShowEdit(true);
  };

  const handleSaveEdit = async () => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}`, {
        method: 'PATCH',
        headers,
        body: JSON.stringify({
          name: editName.trim(),
          description: editDescription.trim(),
          is_private: editPrivate,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not save squad changes. Please try again.');
        return;
      }
      setShowEdit(false);
      await loadSquad();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const doRemoveMember = async (userId) => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}/members/${userId}`, {
        method: 'DELETE',
        headers,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not remove that member. Please try again.');
        return;
      }
      await loadSquad();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const confirmRemoveMember = (item) => {
    showAlert(
      `Remove ${item.display_name || 'Fellow Jeeper'}?`,
      'They will no longer be a member of this squad.',
      [
        { text: 'Cancel' },
        { text: 'Remove', onPress: () => doRemoveMember(item.user_id) },
      ]
    );
  };

  const doTransfer = async (userId) => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}/transfer`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ user_id: userId }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not transfer leadership. Please try again.');
        return;
      }
      await loadSquad();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const confirmTransfer = (item) => {
    showAlert(
      `Make ${item.display_name || 'Fellow Jeeper'} the leader?`,
      'You will become a regular member of this squad.',
      [
        { text: 'Cancel' },
        { text: 'Transfer', onPress: () => doTransfer(item.user_id) },
      ]
    );
  };

  const doDeleteSquad = async () => {
    setActionError('');
    setIsActing(true);
    try {
      const headers = await getAuthHeaders();
      const response = await fetch(`${API_URL}/squads/${id}`, {
        method: 'DELETE',
        headers,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        setActionError(data.detail || 'Could not delete this squad. Please try again.');
        return;
      }
      router.back();
    } catch (e) {
      setActionError('Network error. Could not reach the server.');
    } finally {
      setIsActing(false);
    }
  };

  const confirmDeleteSquad = () => {
    showAlert('Delete this squad?', 'This permanently deletes the squad and all its memberships.', [
      { text: 'Cancel' },
      { text: 'Delete', onPress: doDeleteSquad },
    ]);
  };

  if (status === 'loading') {
    return (
      <View style={[styles.container, styles.centered]}>
        <ActivityIndicator size="large" color="#d4af37" />
      </View>
    );
  }

  if (status === 'locked') {
    return (
      <SafeAreaView style={styles.container}>
        <View style={styles.centered}>
          <Text style={styles.lockIcon}>🔒</Text>
          <Text style={styles.lockTitle}>This squad is private</Text>
          <Text style={styles.lockText}>
            Only members can see its details.
          </Text>
          <TouchableOpacity style={styles.backBtn} onPress={() => router.back()}>
            <Text style={styles.backBtnText}>Go Back</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  if (status !== 'ok' || !squad) {
    return (
      <SafeAreaView style={styles.container}>
        <View style={styles.centered}>
          <Text style={styles.lockTitle}>
            {status === 'notfound' ? 'Squad not found' : 'Could not load this squad'}
          </Text>
          <Text style={styles.lockText}>
            {status === 'notfound'
              ? 'It may have been deleted.'
              : 'Check your connection and try again.'}
          </Text>
          <TouchableOpacity style={styles.backBtn} onPress={() => router.back()}>
            <Text style={styles.backBtnText}>Go Back</Text>
          </TouchableOpacity>
        </View>
      </SafeAreaView>
    );
  }

  // Permission boundary (S5.2, #51): leader-only controls below are
  // conditionally rendered on this flag -- non-leaders never see
  // them in the UI at all (not disabled, not greyed out).
  const isLeader = squad.my_role === 'leader';

  const renderMember = ({ item }) => (
    <View style={styles.memberCard}>
      <View style={styles.memberAvatarContainer}>
        {item.profile_picture_url ? (
          <Image
            source={{
              uri: getImageUrl(item.profile_picture_url),
              headers: {
                'ngrok-skip-browser-warning': 'true',
                'User-Agent': 'JtapApp/1.0',
              },
            }}
            style={styles.memberAvatar}
          />
        ) : (
          <Text style={styles.memberAvatarPlaceholder}>🚙</Text>
        )}
      </View>
      <Text style={styles.memberName} numberOfLines={1}>
        {item.display_name || 'Fellow Jeeper'}
      </Text>
      <View style={[styles.roleBadge, item.role === 'leader' && styles.roleBadgeLeader]}>
        <Text style={[styles.roleText, item.role === 'leader' && styles.roleTextLeader]}>
          {item.role === 'leader' ? 'Leader' : 'Member'}
        </Text>
      </View>
      {item.joined_at ? (
        <Text style={styles.joinedText}>
          Joined {parseUtc(item.joined_at).toLocaleDateString()}
        </Text>
      ) : null}
      {isLeader && item.role !== 'leader' ? (
        <View style={styles.memberActions}>
          <TouchableOpacity
            style={styles.memberActionBtn}
            onPress={() => confirmTransfer(item)}
            disabled={isActing}
          >
            <Text style={styles.memberActionText}>Make Leader</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={styles.memberActionBtn}
            onPress={() => confirmRemoveMember(item)}
            disabled={isActing}
          >
            <Text style={[styles.memberActionText, styles.memberActionDanger]}>Remove</Text>
          </TouchableOpacity>
        </View>
      ) : null}
    </View>
  );

  // Backend sends naive UTC (no suffix); parse as UTC so local display
  // is correct. Same pattern as meetupApi.js, sosApi.js and map.tsx.
  const parseUtc = (iso) =>
    new Date(/Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`);

  const renderFeedEvent = (event, index) => (
    <View
      key={`${event.type}-${event.user_id}-${event.created_at || ''}-${index}`}
      style={styles.feedCard}
    >
      <Text style={styles.feedName}>{event.display_name || 'Fellow Jeeper'}</Text>
      <Text style={styles.feedDetail}>{event.detail}</Text>
      {event.created_at ? (
        <Text style={styles.feedTime}>
          {parseUtc(event.created_at).toLocaleString()}
        </Text>
      ) : null}
    </View>
  );

  return (
    <SafeAreaView style={styles.container}>
      <FlatList
        data={squad.members}
        keyExtractor={(item) => String(item.user_id)}
        renderItem={renderMember}
        numColumns={2}
        columnWrapperStyle={styles.memberRow}
        contentContainerStyle={styles.content}
        refreshing={isRefreshing}
        onRefresh={onRefresh}
        ListHeaderComponent={
          <View>
            <View style={styles.header}>
              <View style={styles.avatarContainer}>
                {squad.avatar_url ? (
                  <Image
                    source={{
                      uri: getImageUrl(squad.avatar_url),
                      headers: {
                        'ngrok-skip-browser-warning': 'true',
                        'User-Agent': 'JtapApp/1.0',
                      },
                    }}
                    style={styles.avatar}
                  />
                ) : (
                  <Text style={styles.avatarPlaceholder}>🛡️</Text>
                )}
              </View>
              <Text style={styles.squadName}>
                {squad.name}{squad.is_private ? ' 🔒' : ''}
              </Text>
              {squad.description ? (
                <Text style={styles.description}>{squad.description}</Text>
              ) : null}
              <Text style={styles.memberCount}>
                {squad.member_count} {squad.member_count === 1 ? 'member' : 'members'}
                {squad.my_role ? ` · You are ${squad.my_role === 'leader' ? 'the leader' : 'a member'}` : ''}
              </Text>
              {/* Membership actions (S2.2, #45). A non-member of a
                  private squad never reaches this header -- the API
                  403s and the locked state renders instead -- so the
                  invite-only note below is a defensive fallback. */}
              {squad.my_role ? (
                <TouchableOpacity
                  style={[styles.leaveBtn, isActing && styles.btnDisabled]}
                  onPress={confirmLeave}
                  disabled={isActing}
                >
                  {isActing
                    ? <ActivityIndicator color="#f28b82" />
                    : <Text style={styles.leaveBtnText}>Leave Squad</Text>}
                </TouchableOpacity>
              ) : squad.is_private ? (
                <Text style={styles.inviteNote}>Invite only — ask a member to invite you.</Text>
              ) : (
                <TouchableOpacity
                  style={[styles.joinBtn, isActing && styles.btnDisabled]}
                  onPress={handleJoin}
                  disabled={isActing}
                >
                  {isActing
                    ? <ActivityIndicator color="#121212" />
                    : <Text style={styles.joinBtnText}>Join Squad</Text>}
                </TouchableOpacity>
              )}
              {actionError ? <Text style={styles.actionError}>{actionError}</Text> : null}
              {/* Invite control (S3.2, #47): members only -- the
                  backend also enforces this with a 403. */}
              {squad.my_role ? (
                <View style={styles.invitePanel}>
                  <TouchableOpacity
                    style={styles.inviteToggleBtn}
                    onPress={() => setShowInvite((prev) => !prev)}
                  >
                    <Text style={styles.inviteToggleBtnText}>
                      {showInvite ? 'Close Invite' : 'Invite Members'}
                    </Text>
                  </TouchableOpacity>
                  {showInvite ? (
                    <View style={styles.inviteSearchBox}>
                      <TextInput
                        style={styles.inviteInput}
                        value={inviteQuery}
                        onChangeText={setInviteQuery}
                        placeholder="Search by name or rig"
                        placeholderTextColor="#8e8e93"
                      />
                      {isSearching ? (
                        <ActivityIndicator color="#d4af37" style={styles.inviteSpinner} />
                      ) : null}
                      {inviteError ? <Text style={styles.actionError}>{inviteError}</Text> : null}
                      {inviteResults.map((item) => (
                        <View key={String(item.id)}>
                          {renderInviteResult({ item })}
                        </View>
                      ))}
                      {inviteResults.length === 0 && inviteQuery.trim().length >= 2 && !isSearching ? (
                        <Text style={styles.inviteEmptyText}>No users found.</Text>
                      ) : null}
                    </View>
                  ) : null}
                </View>
              ) : null}
              {/* Leader controls (S5.2, #51): rendered ONLY for the
                  leader. Edit/Delete use the #50 endpoints and the
                  leader-only DELETE /squads/{id} from S2.8 (#102). */}
              {isLeader ? (
                <View style={styles.leaderPanel}>
                  <TouchableOpacity
                    style={styles.editBtn}
                    onPress={() => (showEdit ? setShowEdit(false) : openEdit())}
                  >
                    <Text style={styles.editBtnText}>{showEdit ? 'Close Edit' : 'Edit Squad'}</Text>
                  </TouchableOpacity>
                  {showEdit ? (
                    <View style={styles.editForm}>
                      <TextInput
                        style={styles.inviteInput}
                        value={editName}
                        onChangeText={setEditName}
                        placeholder="Squad name"
                        placeholderTextColor="#8e8e93"
                      />
                      <TextInput
                        style={[styles.inviteInput, styles.editDescriptionInput]}
                        value={editDescription}
                        onChangeText={setEditDescription}
                        placeholder="Description"
                        placeholderTextColor="#8e8e93"
                        multiline
                      />
                      <TouchableOpacity
                        style={styles.privateToggle}
                        onPress={() => setEditPrivate((prev) => !prev)}
                      >
                        <Text style={styles.privateToggleText}>
                          Private squad: {editPrivate ? 'On' : 'Off'}
                        </Text>
                      </TouchableOpacity>
                      <TouchableOpacity
                        style={[styles.saveEditBtn, isActing && styles.btnDisabled]}
                        onPress={handleSaveEdit}
                        disabled={isActing}
                      >
                        {isActing
                          ? <ActivityIndicator color="#121212" />
                          : <Text style={styles.saveEditBtnText}>Save Changes</Text>}
                      </TouchableOpacity>
                    </View>
                  ) : null}
                  <TouchableOpacity
                    style={[styles.deleteBtn, isActing && styles.btnDisabled]}
                    onPress={confirmDeleteSquad}
                    disabled={isActing}
                  >
                    <Text style={styles.deleteBtnText}>Delete Squad</Text>
                  </TouchableOpacity>
                </View>
              ) : null}
            </View>
            <Text style={styles.sectionHeader}>Members</Text>
          </View>
        }
        ListEmptyComponent={
          <Text style={styles.emptyText}>No members to show.</Text>
        }
        ListFooterComponent={
          squad.my_role ? (
            <View style={styles.feedSection}>
              <Text style={styles.sectionHeader}>Squad Activity</Text>
              {!feedLoaded ? (
                <ActivityIndicator color="#d4af37" />
              ) : feedError ? (
                <Text style={styles.emptyText}>
                  {"Couldn't load squad activity — pull to refresh to try again."}
                </Text>
              ) : feedEvents.length === 0 ? (
                <Text style={styles.emptyText}>
                  {'No squad activity yet'}
                </Text>
              ) : (
                feedEvents.map((event, index) => renderFeedEvent(event, index))
              )}
            </View>
          ) : null
        }
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#121212' },
  centered: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 24 },
  content: { padding: 20 },
  header: { alignItems: 'center', marginBottom: 20 },
  avatarContainer: {
    width: 88, height: 88, borderRadius: 44, backgroundColor: '#2c2c2e',
    justifyContent: 'center', alignItems: 'center', overflow: 'hidden', marginBottom: 14,
  },
  avatar: { width: '100%', height: '100%' },
  avatarPlaceholder: { fontSize: 40 },
  squadName: { fontSize: 26, fontWeight: '700', color: '#fff', textAlign: 'center' },
  description: { fontSize: 15, color: '#aaa', textAlign: 'center', marginTop: 8 },
  memberCount: { fontSize: 14, color: '#8e8e93', marginTop: 10 },
  joinBtn: {
    backgroundColor: '#D4AF37', borderRadius: 10, alignSelf: 'stretch',
    paddingVertical: 13, alignItems: 'center', marginTop: 16,
  },
  joinBtnText: { color: '#121212', fontSize: 16, fontWeight: '600' },
  leaveBtn: {
    backgroundColor: '#1e1e1e', borderRadius: 10, alignSelf: 'stretch',
    borderWidth: 1, borderColor: '#f28b82',
    paddingVertical: 13, alignItems: 'center', marginTop: 16,
  },
  leaveBtnText: { color: '#f28b82', fontSize: 16, fontWeight: '600' },
  btnDisabled: { opacity: 0.6 },
  inviteNote: { fontSize: 14, color: '#8e8e93', marginTop: 16, textAlign: 'center' },
  invitePanel: { alignSelf: 'stretch', marginTop: 16 },
  inviteToggleBtn: {
    backgroundColor: '#1e1e1e', borderRadius: 10, alignSelf: 'stretch',
    borderWidth: 1, borderColor: '#D4AF37',
    paddingVertical: 12, alignItems: 'center',
  },
  inviteToggleBtnText: { color: '#D4AF37', fontSize: 15, fontWeight: '600' },
  inviteSearchBox: { marginTop: 12 },
  inviteInput: {
    backgroundColor: '#1e1e1e', borderRadius: 10, borderWidth: 1,
    borderColor: '#2c2c2e', color: '#fff', fontSize: 15,
    paddingHorizontal: 14, paddingVertical: 11,
  },
  inviteSpinner: { marginTop: 10 },
  inviteRow: {
    flexDirection: 'row', alignItems: 'center',
    backgroundColor: '#1e1e1e', borderRadius: 10,
    paddingHorizontal: 12, paddingVertical: 9, marginTop: 8,
  },
  inviteAvatarContainer: {
    width: 38, height: 38, borderRadius: 19, backgroundColor: '#2c2c2e',
    justifyContent: 'center', alignItems: 'center', overflow: 'hidden', marginRight: 10,
  },
  inviteAvatar: { width: '100%', height: '100%' },
  inviteAvatarPlaceholder: { fontSize: 18 },
  inviteName: { flex: 1, fontSize: 15, fontWeight: '600', color: '#fff' },
  inviteStateText: { fontSize: 13, color: '#8e8e93', fontWeight: '600' },
  inviteSendBtn: {
    backgroundColor: '#D4AF37', borderRadius: 8,
    paddingHorizontal: 14, paddingVertical: 7,
  },
  inviteSendBtnText: { color: '#121212', fontSize: 14, fontWeight: '600' },
  inviteEmptyText: { color: '#8e8e93', fontSize: 14, textAlign: 'center', marginTop: 10 },
  leaderPanel: { alignSelf: 'stretch', marginTop: 16 },
  editBtn: {
    backgroundColor: '#1e1e1e', borderRadius: 10, alignSelf: 'stretch',
    borderWidth: 1, borderColor: '#D4AF37',
    paddingVertical: 12, alignItems: 'center',
  },
  editBtnText: { color: '#D4AF37', fontSize: 15, fontWeight: '600' },
  editForm: { marginTop: 12 },
  editDescriptionInput: { marginTop: 10, minHeight: 60, textAlignVertical: 'top' },
  privateToggle: {
    backgroundColor: '#1e1e1e', borderRadius: 10, borderWidth: 1,
    borderColor: '#2c2c2e', paddingVertical: 11, paddingHorizontal: 14, marginTop: 10,
  },
  privateToggleText: { color: '#fff', fontSize: 15 },
  saveEditBtn: {
    backgroundColor: '#D4AF37', borderRadius: 10, alignSelf: 'stretch',
    paddingVertical: 12, alignItems: 'center', marginTop: 12,
  },
  saveEditBtnText: { color: '#121212', fontSize: 15, fontWeight: '600' },
  deleteBtn: {
    backgroundColor: '#1e1e1e', borderRadius: 10, alignSelf: 'stretch',
    borderWidth: 1, borderColor: '#e5484d',
    paddingVertical: 12, alignItems: 'center', marginTop: 12,
  },
  deleteBtnText: { color: '#e5484d', fontSize: 15, fontWeight: '600' },
  feedSection: { marginTop: 24 },
  feedCard: {
    backgroundColor: '#1e1e1e', borderRadius: 12,
    padding: 14, marginBottom: 10,
  },
  feedName: { fontSize: 15, fontWeight: '700', color: '#fff' },
  feedDetail: { fontSize: 14, color: '#ddd', marginTop: 4 },
  feedTime: { fontSize: 12, color: '#8e8e93', marginTop: 6 },
  memberActions: { marginTop: 10, alignSelf: 'stretch' },
  memberActionBtn: {
    borderWidth: 1, borderColor: '#2c2c2e', borderRadius: 8,
    paddingVertical: 6, alignItems: 'center', marginTop: 6,
  },
  memberActionText: { color: '#D4AF37', fontSize: 12, fontWeight: '600' },
  memberActionDanger: { color: '#e5484d' },
  actionError: { color: '#f28b82', fontSize: 14, marginTop: 12, textAlign: 'center' },
  sectionHeader: { fontSize: 18, fontWeight: 'bold', color: '#fff', marginBottom: 12 },
  memberRow: { justifyContent: 'space-between', marginBottom: 12 },
  memberCard: {
    width: '48%', backgroundColor: '#1e1e1e', borderRadius: 12,
    padding: 14, alignItems: 'center',
  },
  memberAvatarContainer: {
    width: 56, height: 56, borderRadius: 28, backgroundColor: '#2c2c2e',
    justifyContent: 'center', alignItems: 'center', overflow: 'hidden', marginBottom: 10,
  },
  memberAvatar: { width: '100%', height: '100%' },
  memberAvatarPlaceholder: { fontSize: 26 },
  roleBadge: {
    backgroundColor: '#2c2c2e', borderRadius: 8,
    paddingHorizontal: 10, paddingVertical: 4,
  },
  roleBadgeLeader: { backgroundColor: '#D4AF37' },
  roleText: { fontSize: 13, fontWeight: '600', color: '#fff' },
  roleTextLeader: { color: '#121212' },
  memberName: { fontSize: 14, fontWeight: '600', color: '#fff', marginTop: 8, marginBottom: 8, textAlign: 'center' },
  joinedText: { fontSize: 12, color: '#8e8e93', marginTop: 8 },
  emptyText: { color: '#8e8e93', fontSize: 15, textAlign: 'center', marginTop: 12 },
  lockIcon: { fontSize: 44, marginBottom: 16 },
  lockTitle: { fontSize: 22, fontWeight: '700', color: '#fff', textAlign: 'center' },
  lockText: {
    fontSize: 15, color: '#aaa', textAlign: 'center', marginTop: 10, lineHeight: 21,
  },
  backBtn: {
    backgroundColor: '#D4AF37', borderRadius: 10,
    paddingVertical: 12, paddingHorizontal: 28, marginTop: 24,
  },
  backBtnText: { color: '#121212', fontSize: 16, fontWeight: '600' },
});
