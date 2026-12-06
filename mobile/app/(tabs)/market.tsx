import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  View, Text, StyleSheet, ScrollView, TouchableOpacity, ActivityIndicator,
  RefreshControl, Modal, TextInput, Image, Animated, Dimensions,
} from 'react-native';
import * as ImagePicker from 'expo-image-picker';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useLocalSearchParams, useRouter } from 'expo-router';
import * as Notifications from 'expo-notifications';
import * as Location from 'expo-location';
import { showAlert } from '../themedAlert.js';
import {
  listMarketplace, createListing, updateListing, deleteListing, markListingSold, getListing,
  listMyListings, repostListing, photoUrl, MARKET_CATEGORIES, MARKET_CONDITIONS, reportListing, REPORT_REASONS,
  listSavedSearches, saveSearch, deleteSavedSearch, listFavorites, favoriteListing, unfavoriteListing, updateListingPrice,
  getPriceHistory,
} from '../marketApi.js';

// Rotating marketplace header banners (bundled assets).
const MARKET_HEADERS = [
  require('../../assets/market-headers/market-parts.webp'),
  require('../../assets/market-headers/market-garage.webp'),
  require('../../assets/market-headers/market-tailgate.webp'),
];
const SCREEN_WIDTH = Dimensions.get('window').width;
const MARKET_HEADER_KEY = 'jtap_market_header_idx';
const RADIUS_OPTIONS = [5, 10, 25, 50];

function timeAgo(iso) {
  if (!iso) return '';
  const s = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

function formatPrice(p) {
  const n = Number(p);
  if (!n) return 'Free';
  return `$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

const LISTING_EXPIRY_DAYS = 30;

function parseUtc(iso) {
  if (!iso) return null;
  const hasTz = /[zZ]|[+-]\d{2}:?\d{2}$/.test(iso);
  const d = new Date(hasTz ? iso : iso + 'Z');
  return Number.isNaN(d.getTime()) ? null : d;
}

function listingAgeDays(l) {
  const d = parseUtc(l && l.created_at);
  if (!d) return 0;
  return Math.max(0, Math.floor((Date.now() - d.getTime()) / 86400000));
}

function listingStatus(l) {
  if (l.is_sold) return 'Sold';
  if (listingAgeDays(l) >= LISTING_EXPIRY_DAYS) return 'Expired';
  return 'Active';
}

function ageLabel(l) {
  const days = listingAgeDays(l);
  if (days <= 0) return 'Listed today';
  if (days === 1) return '1 day old';
  return `${days} days old`;
}

const friendlyError = (message) => {
  if (!message) return null;
  try {
    const parsed = JSON.parse(message);
    if (typeof parsed.detail === 'string') return parsed.detail;
    if (Array.isArray(parsed.detail) && parsed.detail[0]?.msg) return parsed.detail[0].msg;
  } catch {
    // Not JSON — use it as-is.
  }
  return message;
};

export default function MarketScreen() {
  const router = useRouter();
  const params = useLocalSearchParams();
  const [listings, setListings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [query, setQuery] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [category, setCategory] = useState('All');
  const [radius, setRadius] = useState(null);
  const [condFilter, setCondFilter] = useState('');
  const [myUserId, setMyUserId] = useState(null);
  const [userIdLoaded, setUserIdLoaded] = useState(false);
  const [selected, setSelected] = useState(null);
  const [priceHistory, setPriceHistory] = useState(null);
  const [showPriceEdit, setShowPriceEdit] = useState(false);
  const [favIds, setFavIds] = useState([]);
  const [priceDraft, setPriceDraft] = useState('');
  const [watchListings, setWatchListings] = useState([]);
  const [watchMode, setWatchMode] = useState(false);
  const [savedSearches, setSavedSearches] = useState([]);
  const [showSaved, setShowSaved] = useState(false);
  const [showReport, setShowReport] = useState(false);
  const [reportReason, setReportReason] = useState('Scam');
  const [reportNote, setReportNote] = useState('');
  const [reporting, setReporting] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  const [zoomPhoto, setZoomPhoto] = useState(false);
  const [photoIndex, setPhotoIndex] = useState(0);
  const [loadError, setLoadError] = useState(null);
  const [buyerLoc, setBuyerLoc] = useState(null);
  const [locDenied, setLocDenied] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const { status } = await Location.requestForegroundPermissionsAsync();
        if (status !== 'granted') { setLocDenied(true); return; }
        const pos = await Location.getCurrentPositionAsync({});
        setBuyerLoc({ lat: pos.coords.latitude, lng: pos.coords.longitude });
      } catch (e) { setLocDenied(true); }
    })();
  }, []);
  const [view, setView] = useState('feed');
  const [myListings, setMyListings] = useState([]);
  const [myLoading, setMyLoading] = useState(false);
  const [headerIdx, setHeaderIdx] = useState(0);
  const headerFade = useRef(new Animated.Value(1)).current;

  // Load the user's chosen marketplace header; tapping the header switches it.
  useEffect(() => {
    AsyncStorage.getItem(MARKET_HEADER_KEY).then((v) => {
      const n = parseInt(v, 10);
      if (!Number.isNaN(n) && n >= 0 && n < MARKET_HEADERS.length) setHeaderIdx(n);
    }).catch(() => {});
  }, []);

  const chooseHeader = (i) => {
    const next = ((i % MARKET_HEADERS.length) + MARKET_HEADERS.length) % MARKET_HEADERS.length;
    if (next === headerIdx) return;
    Animated.timing(headerFade, { toValue: 0, duration: 250, useNativeDriver: true }).start(() => {
      setHeaderIdx(next);
      AsyncStorage.setItem(MARKET_HEADER_KEY, String(next)).catch(() => {});
      Animated.timing(headerFade, { toValue: 1, duration: 250, useNativeDriver: true }).start();
    });
  };

  // create-form state
  const [cPhotos, setCPhotos] = useState([]);
  const [cTitle, setCTitle] = useState('');
  const [cPrice, setCPrice] = useState('');
  const [cCategory, setCCategory] = useState('Other');
  const [cCondition, setCCondition] = useState('');
  const [conditionError, setConditionError] = useState('');
  const [cDesc, setCDesc] = useState('');
  const [cContact, setCContact] = useState('');
  const [cObo, setCObo] = useState(false);
  const [cTrades, setCTrades] = useState(false);
  const [posting, setPosting] = useState(false);
  const [editing, setEditing] = useState(null);
  const [titleError, setTitleError] = useState('');

  useEffect(() => {
    AsyncStorage.getItem('userId')
      .then((id) => { setMyUserId(id); setUserIdLoaded(true); })
      .catch(() => setUserIdLoaded(true));
  }, []);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(query.trim()), 400);
    return () => clearTimeout(t);
  }, [query]);

  // Open a specific listing when navigated here with ?listingId= (e.g. from a seller's profile).
  useEffect(() => {
    const openId = params.listingId;
    if (!openId) return;
    router.setParams({ listingId: undefined }); // consume once so refocus doesn't reopen
    (async () => {
      try {
        const listing = await getListing(openId);
        setSelected(listing);
      } catch (e) {
        // listing may be gone; fall through to the normal list
      }
    })();
  }, [params.listingId]);

  const load = useCallback(async () => {
    try {
      setLoadError(null);
      const data = await listMarketplace({ q: debouncedQ, category, condition: condFilter || undefined, lat: buyerLoc?.lat, lng: buyerLoc?.lng, radiusMiles: buyerLoc ? radius : null });
      setListings(data.listings || []);
    } catch (e) {
      setLoadError(e.message || 'Could not load marketplace.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [debouncedQ, category, condFilter, buyerLoc, radius]);

  const loadSaved = useCallback(async () => {
    try {
      const data = await listSavedSearches();
      setSavedSearches(data.saved_searches || []);
    } catch (e) { /* saved searches are optional UI */ }
  }, []);
  
  useEffect(() => { if (myUserId) loadSaved(); }, [myUserId, loadSaved]);

  const loadFavorites = useCallback(async () => {
    try {
      const data = await listFavorites();
      const rows = data.listings || [];
      setWatchListings(rows);
      setFavIds(rows.map((x) => x.id));
    } catch (e) { /* watchlist is optional UI */ }
  }, []);
  
  useEffect(() => { if (myUserId) loadFavorites(); }, [myUserId, loadFavorites]);

  useEffect(() => { if (myUserId) loadFavorites(); }, [myUserId, loadFavorites]);

  useEffect(() => {
    if (!showCreate) return;
    let cancelled = false;
    getPriceHistory(cCategory)
      .then((h) => { if (!cancelled) setPriceHistory(h); })
      .catch(() => { if (!cancelled) setPriceHistory(null); });
    return () => { cancelled = true; };
  }, [showCreate, cCategory]);

  useEffect(() => { setLoading(true); load(); }, [load]);

  const loadMine = useCallback(async () => {
    if (!myUserId) return;
    setMyLoading(true);
    try {
      const data = await listMyListings(myUserId);
      setMyListings(data.listings || []);
    } catch (e) {
      showAlert('Could not load your listings', e.message || 'Please try again.');
    } finally {
      setMyLoading(false);
    }
  }, [myUserId]);
  
  useEffect(() => { if (view === 'mine') loadMine(); }, [view, loadMine]);
  
  const openMyListings = () => {
    if (!userIdLoaded) return;
    if (!myUserId) { router.replace('/'); return; }
    setView('mine');
  };

  const onRefresh = () => { setRefreshing(true); load(); };

  const takePhoto = async () => {
    const existingCount = editing
      ? (editing.photo_urls && editing.photo_urls.length ? editing.photo_urls : [editing.photo_url]).filter(Boolean).length
      : 0;
    if (existingCount + cPhotos.length >= 5) {
      showAlert('Maximum 5 photos per listing', 'Remove a photo before adding another.');
      return;
    }
    const perm = await ImagePicker.requestCameraPermissionsAsync();
    if (!perm.granted) {
      showAlert('Permission needed', 'Allow camera access to snap a photo of your item. Listings use live camera photos only, so buyers know every listing is real.');
      return;
    }
    const result = await ImagePicker.launchCameraAsync({
      mediaTypes: ImagePicker.MediaTypeOptions.Images,
      allowsEditing: false,
      quality: 0.8,
    });
    if (!result.canceled) setCPhotos((prev) => [...prev, result.assets[0].uri]);
  };

  const resetCreate = () => {
    setCPhotos([]); setCTitle(''); setCPrice('');
    setCCategory('Other'); setCDesc(''); setCContact('');
    setCCondition(''); setConditionError('');
    setCObo(false); setCTrades(false); setPriceHistory(null);
    setEditing(null); setTitleError('');
  };

  const openEdit = (listing) => {
    setEditing(listing);
    setCPhotos([]);
    setCTitle(listing.title || '');
    setCPrice(listing.price != null ? String(listing.price) : '');
    setCCategory(listing.category || 'Other');
    setCCondition(listing.condition || '');
    setCDesc(listing.description || '');
    setCContact(listing.contact_info || '');
    setTitleError('');
    setSelected(null);
    setShowCreate(true);
  };
  
  const handlePost = async () => {
    if (!editing && cPhotos.length === 0) { showAlert('Photo required', 'Add at least one photo of the item.'); return; }
    if (!cTitle.trim()) {
      if (editing) { setTitleError('Listing title is required'); return; }
      showAlert('Title required', 'Give your listing a title.'); return;
    }
    if (!cDesc.trim()) { showAlert('Description required', 'Describe the item.'); return; }
    if (!cContact.trim()) { showAlert('Contact info required', 'Tell buyers how to reach you.'); return; }
    if (!cCondition) { setConditionError('Item condition is required'); return; }
    const price = parseFloat(cPrice);
    if (cPrice.trim() && (isNaN(price) || price < 0)) {
      showAlert('Invalid price', 'Enter a valid price (numbers only).'); return;
    }
    setPosting(true);
    try {
      if (editing) {
        const updated = await updateListing(editing.id, {
          photoUris: cPhotos, title: cTitle.trim(), price: isNaN(price) ? 0 : price,
          description: cDesc.trim(), contactInfo: cContact.trim(), category: cCategory,
        });
        setShowCreate(false);
        resetCreate();
        setSelected(updated);
        load();
        loadMine();
        showAlert('Saved', 'Your listing has been updated.');
      } else {
        await createListing({
          photoUris: cPhotos, title: cTitle.trim(), price: isNaN(price) ? 0 : price,
          description: cDesc.trim(), contactInfo: cContact.trim(), category: cCategory,
          condition: cCondition,
          isObo: cObo, acceptsTrades: cTrades,
        });
        setShowCreate(false);
        resetCreate();
        load();
        loadMine();
        showAlert('Posted', 'Your listing is live on the marketplace.');
      }
    } catch (e) {
      showAlert(editing ? 'Save failed' : 'Post failed',
        friendlyError(e.message) || (editing ? 'Could not save your listing.' : 'Could not post your listing.'));
    } finally {
      setPosting(false);
    }
  };

  const handleDelete = (listing) => {
    showAlert('Delete listing?', `"${listing.title}" will be removed permanently.`, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Delete', style: 'destructive',
        onPress: async () => {
          try {
            await deleteListing(listing.id);
            setSelected(null);
            load();
            loadMine();
          } catch (e) {
            showAlert('Delete failed', e.message || 'Could not delete the listing.');
          }
        },
      },
    ]);
  };

  const handleToggleSold = async (listing) => {
    try {
      const updated = await markListingSold(listing.id, !listing.is_sold);
      setSelected(updated);
      load();
      loadMine();
    } catch (e) {
      showAlert('Update failed', e.message || 'Could not update the listing.');
    }
  };

  const toggleFavorite = async (l) => {
    try {
      if (favIds.includes(l.id)) {
        await unfavoriteListing(l.id);
      } else {
        await favoriteListing(l.id);
      }
      loadFavorites();
    } catch (e) {
      showAlert('Watchlist', e.message);
    }
  };
  const handleSavePrice = async () => {
    const val = parseFloat(priceDraft);
    if (isNaN(val) || val < 0) {
      showAlert('Edit price', 'Enter a valid price (0 or more)');
      return;
    }
    try {
      const updated = await updateListingPrice(selected.id, val);
      setSelected(updated);
      setShowPriceEdit(false);
      load();
      showAlert('Edit price', 'Price updated');
    } catch (e) {
      showAlert('Edit price', e.message);
    }
  };
  
  const handleSaveSearch = async () => {
    try {
      await saveSearch(debouncedQ.trim(), category);
      loadSaved();
      const { status } = await Notifications.getPermissionsAsync();
      if (status !== 'granted') {
        showAlert('Saved search', 'Push notifications are disabled — enable them in Settings to receive alerts');
      } else {
        showAlert('Saved search', "Saved. We'll alert you when a match is posted.");
      }
    } catch (e) {
      showAlert('Save search', e.message);
    }
  };
  
  const handleDeleteSaved = async (id) => {
    try {
      await deleteSavedSearch(id);
      loadSaved();
    } catch (e) {
      showAlert('Saved searches', e.message);
    }
  };
  
  const handleReport = async () => {
    if (!selected) return;
    setReporting(true);
    try {
      await reportListing(selected.id, reportReason, reportNote.trim());
      setShowReport(false);
      setSelected(null);
      load();
      showAlert('Report submitted', "Thanks - we'll review this listing");
    } catch (e) {
      setShowReport(false);
      let msg = e.message;
      try { const j = JSON.parse(msg); if (j.detail) msg = j.detail; } catch (_) {}
      showAlert('Report', msg.includes('already reported')
        ? "You've already reported this listing" : msg);
    } finally {
      setReporting(false);
    }
  };
  
  const messageSeller = (l) => {
    setSelected(null);
    router.push({
      pathname: '/(tabs)/chat',
      params: {
        dmUserId: String(l.user_id),
        dmName: l.seller_name || 'Seller',
        draft: `Hi, is "${l.title}" still available?`,
      },
    });
  };
  
  const openSellerRig = (l) => {
    if (!l.seller_has_rig) return;
    if (l.seller_rig_private) {
      showAlert('Private profile', 'This rig profile is private');
      return;
    }
    setSelected(null);
    router.push(`/rig/${l.user_id}`);
  };
  
  const distanceLabel = (l) => {
    if (locDenied) return null;
    if (l.location_hidden) return 'Location hidden';
    if (l.distance_miles != null) return l.distance_miles < 1 ? '<1 mi away' : `${Math.round(l.distance_miles)} mi away`;
    return null;
  };
  
  const handleRepost = async (l) => {
    try {
      await repostListing(l.id);
      showAlert('Reposted', 'Your listing is live again for 30 days.');
      loadMine();
      load();
    } catch (e) {
      showAlert('Repost failed', e.message || 'Could not repost the listing.');
    }
  };

  const renderCard = (l) => {
    const isMine = myUserId && String(l.user_id) === String(myUserId);
    return (
      <TouchableOpacity key={l.id} style={styles.card} onPress={() => { setPhotoIndex(0); setSelected(l); }} activeOpacity={0.85}>
        {photoUrl(l.photo_url) ? (
          <Image source={{ uri: photoUrl(l.photo_url) }} style={styles.photo} resizeMode="cover" />
        ) : (
          <View style={[styles.photo, styles.photoFallback]}><Text style={styles.photoEmoji}>🏷️</Text></View>
        )}
        {l.is_sold && (
          <View style={styles.soldBanner}><Text style={styles.soldText}>SOLD</Text></View>
        )}
        {!isMine && (
          <TouchableOpacity style={styles.heartBtn} onPress={() => toggleFavorite(l)}>
            <Text style={[styles.heartText, favIds.includes(l.id) && styles.heartTextOn]}>
              {favIds.includes(l.id) ? '♥' : '♡'}
            </Text>
          </TouchableOpacity>
        )}
        <View style={styles.cbody}>
          <View style={styles.row1}>
            <Text style={styles.title} numberOfLines={1}>{l.title}</Text>
            <Text style={styles.price}>{formatPrice(l.price)}{l.is_obo ? ' OBO' : ''}</Text>
          </View>
          <Text style={styles.meta}>{l.seller_name}{l.seller_verified && <Text style={styles.verifiedBadge}> ✓ Verified</Text>} · {timeAgo(l.created_at)}</Text>

          {distanceLabel(l) && l.user_id !== myUserId && <Text style={styles.distText}>{distanceLabel(l)}</Text>}
          {!!l.condition && (
            <View style={styles.condBadge}><Text style={styles.condBadgeText}>{l.condition}</Text></View>
          )}
          <Text style={styles.desc} numberOfLines={2}>{l.description}</Text>
          <View style={styles.sellerRow}>
            <View style={styles.avatar}>
              <Text style={styles.avatarText}>{(l.seller_name || '?')[0].toUpperCase()}</Text>
            </View>
            <Text style={styles.sname} numberOfLines={1}>{l.seller_name}</Text>
            {isMine ? (
              <Text style={styles.mineTag}>Your listing</Text>
            ) : (
              <View style={styles.contactBtn}><Text style={styles.contactText}>Contact</Text></View>
            )}
          </View>
        </View>
      </TouchableOpacity>
    );
  };

  const renderMyCard = (l) => {
    const status = listingStatus(l);
    const chipStyle = status === 'Sold' ? styles.statusSold
      : status === 'Expired' ? styles.statusExpired : styles.statusActive;
    return (
      <View key={l.id} style={styles.card}>
        <TouchableOpacity onPress={() => setSelected(l)} activeOpacity={0.85}>
          {photoUrl(l.photo_url) ? (
            <Image source={{ uri: photoUrl(l.photo_url) }} style={styles.photo} resizeMode="cover" />
          ) : (
            <View style={[styles.photo, styles.photoFallback]}><Text style={styles.photoEmoji}>🏷️</Text></View>
          )}
          {l.is_sold && (
            <View style={styles.soldBanner}><Text style={styles.soldText}>SOLD</Text></View>
          )}
          <View style={styles.cbody}>
            <View style={styles.row1}>
              <Text style={styles.title} numberOfLines={1}>{l.title}</Text>
              <Text style={styles.price}>{formatPrice(l.price)}</Text>
            </View>
            <View style={styles.statusRow}>
              <View style={[styles.statusChip, chipStyle]}>
                <Text style={styles.statusText}>{status}</Text>
              </View>
              <Text style={styles.myMeta}>{ageLabel(l)}</Text>
            </View>
            <Text style={styles.desc} numberOfLines={2}>{l.description}</Text>
          </View>
        </TouchableOpacity>
        {status === 'Expired' && (
          <TouchableOpacity style={styles.repostBtn} onPress={() => handleRepost(l)} activeOpacity={0.85}>
            <Text style={styles.repostBtnText}>Repost</Text>
          </TouchableOpacity>
        )}
      </View>
    );
  };

  const isMineSelected = selected && myUserId && String(selected.user_id) === String(myUserId);

  const visibleMine = myListings.filter((l) => {
    const q = debouncedQ.trim().toLowerCase();
    if (!q) return true;
    return (l.title || '').toLowerCase().includes(q)
      || (l.description || '').toLowerCase().includes(q);
  });

  return (
    <View style={styles.container}>
      <TouchableOpacity
        activeOpacity={0.95}
        onPress={() => chooseHeader(headerIdx + 1)}
        style={styles.marketHeader}
      >
        <Animated.Image
          source={MARKET_HEADERS[headerIdx]}
          style={[styles.marketHeaderImg, { opacity: headerFade }]}
          resizeMode="cover"
        />
        <View style={styles.marketHeaderDim} />
        <Text style={styles.marketSwitchHint}>tap to switch</Text>
        <View style={styles.marketHeaderTextWrap}>
          <Text style={styles.marketHeaderTitle}>Marketplace</Text>
        </View>
        <View style={styles.marketDots}>
          {MARKET_HEADERS.map((_, i) => (
            <View key={i} style={[styles.marketDot, i === headerIdx && styles.marketDotActive]} />
          ))}
        </View>
      </TouchableOpacity>
      <View style={styles.searchWrap}>
        <TextInput
          style={styles.search}
          placeholder="Search parts, gear, ducks…"
          placeholderTextColor="#8e8e93"
          value={query}
          onChangeText={setQuery}
          returnKeyType="search"
        />
      </View>

      <TouchableOpacity style={styles.watchRow} onPress={() => setWatchMode(!watchMode)}>
        <Text style={styles.watchToggle}>
          {watchMode ? '♥ Watchlist — tap to return to the feed' : `♥ Watchlist (${favIds.length})`}
        </Text>
      </TouchableOpacity>

      <View style={styles.savedRow}>
        <TouchableOpacity style={styles.saveSearchBtn} onPress={handleSaveSearch}>
          <Text style={styles.saveSearchText}>Save this search</Text>
        </TouchableOpacity>
        <TouchableOpacity onPress={() => setShowSaved(!showSaved)}>
          <Text style={styles.savedToggle}>{`Saved searches (${savedSearches.length})`}</Text>
        </TouchableOpacity>
      </View>
      {showSaved && savedSearches.map((s) => (
        <View key={s.id} style={styles.savedItem}>
          <Text style={styles.savedItemText}>{`${s.query || 'Any keywords'} · ${s.category}`}</Text>
          <TouchableOpacity onPress={() => handleDeleteSaved(s.id)}>
            <Text style={styles.savedDelete}>Delete</Text>
          </TouchableOpacity>
        </View>
      ))}

      <View style={styles.viewRow}>
        <TouchableOpacity style={[styles.viewBtn, view === 'feed' && styles.viewBtnOn]}
          onPress={() => setView('feed')} activeOpacity={0.85}>
          <Text style={[styles.viewBtnText, view === 'feed' && styles.viewBtnTextOn]}>All Listings</Text>
        </TouchableOpacity>
        <TouchableOpacity style={[styles.viewBtn, view === 'mine' && styles.viewBtnOn]}
          onPress={openMyListings} activeOpacity={0.85}>
          <Text style={[styles.viewBtnText, view === 'mine' && styles.viewBtnTextOn]}>My Listings</Text>
        </TouchableOpacity>
      </View>

      {view === 'feed' && (
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}
        contentContainerStyle={styles.chips}>
        {MARKET_CATEGORIES.map((c) => (
          <TouchableOpacity key={c} style={[styles.chip, category === c && styles.chipOn]}
            onPress={() => setCategory(c)}>
            <Text style={[styles.chipText, category === c && styles.chipTextOn]}>{c}</Text>
          </TouchableOpacity>
        ))}
      </ScrollView>
      )}

      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}>
        {['', ...MARKET_CONDITIONS].map((c) => (
          <TouchableOpacity key={c || 'all'} onPress={() => setCondFilter(c)}
            style={[styles.chip, condFilter === c && styles.chipOn]}>
            <Text style={[styles.chipText, condFilter === c && styles.chipTextOn]}>{c || 'All conditions'}</Text>
          </TouchableOpacity>
        ))}
      </ScrollView>
      {locDenied && <Text style={styles.locPrompt}>Enable location to see distances</Text>}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}
        contentContainerStyle={styles.chips}>
          <TouchableOpacity style={[styles.chip, radius === null && styles.chipOn]}
            onPress={() => setRadius(null)}>
            <Text style={[styles.chipText, radius === null && styles.chipTextOn]}>Any distance</Text>
          </TouchableOpacity>
          {RADIUS_OPTIONS.map((r) => (
            <TouchableOpacity key={r} disabled={locDenied} style={[styles.chip, radius === r && styles.chipOn]}
              onPress={() => setRadius(r)}>
              <Text style={[styles.chipText, radius === r && styles.chipTextOn]}>{r} mi</Text>
          </TouchableOpacity>
        ))}
      </ScrollView>

      {view === 'mine' ? (
        myLoading ? (
          <View style={styles.center}><ActivityIndicator size="large" color="#d4af37" /></View>
        ) : myListings.length === 0 ? (
        <View style={styles.center}>
          <Text style={styles.empty}>No listings</Text>
          <TouchableOpacity style={styles.retryBtn} onPress={() => setShowCreate(true)}>
            <Text style={styles.retryText}>Create listing</Text>
          </TouchableOpacity>
        </View>
        ) : (
          <ScrollView style={styles.feed} contentContainerStyle={{ paddingBottom: 110 }}
            refreshControl={<RefreshControl refreshing={myLoading} onRefresh={loadMine}
              tintColor="#d4af37" colors={['#d4af37']} />}>
            {visibleMine.map(renderMyCard)}
          </ScrollView>
        )
      ) : loading ? (
        <View style={styles.center}><ActivityIndicator size="large" color="#d4af37" /></View>
      ) : loadError ? (
        <View style={styles.center}>
          <Text style={styles.errorText}>{loadError}</Text>
          <TouchableOpacity style={styles.retryBtn} onPress={() => { setLoading(true); load(); }}>
            <Text style={styles.retryText}>Retry</Text>
          </TouchableOpacity>
        </View>
      ) : visibleMine.length === 0 ? (
        <View style={styles.center}>
          <Text style={styles.empty}>No listings match your search.</Text>
        </View>
        ) : (
        <ScrollView style={styles.feed} contentContainerStyle={{ paddingBottom: 110 }}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh}
            tintColor="#d4af37" colors={['#d4af37']} />}>
          {(watchMode ? watchListings : listings).length === 0 ? (
            <Text style={styles.empty}>
          {watchMode
            ? 'No favorites yet — tap the heart on a listing to watch it'
            : radius != null && buyerLoc
            ? `No listings within ${radius} miles. Try widening your search.`
                : debouncedQ || category !== 'All'
                  ? 'No listings match your search.'
                  : 'No listings yet. Tap + to post the first one.'}
            </Text>
          ) : (watchMode ? watchListings : listings).map(renderCard)}
        </ScrollView>
      )}

      <TouchableOpacity style={styles.fab} onPress={() => setShowCreate(true)} activeOpacity={0.8}>
        <Text style={styles.fabText}>+</Text>
      </TouchableOpacity>

      {/* Detail modal */}
      <Modal visible={!!selected} animationType="slide" transparent
        onRequestClose={() => setSelected(null)}>
        <View style={styles.modalOverlay}>
          <View style={styles.detailBox}>
            <ScrollView>
            {selected && (() => {
              const photos = (selected.photo_urls && selected.photo_urls.length
                ? selected.photo_urls : [selected.photo_url]).filter(Boolean);
              if (!photos.length) return null;
              if (photos.length === 1) {
                return (
                  <TouchableOpacity onPress={() => setZoomPhoto(true)} activeOpacity={0.9}>
                    <Image source={{ uri: photoUrl(photos[0]) }} style={styles.detailPhoto} resizeMode="cover" />
                  </TouchableOpacity>
                );
              }
              return (
                <View>
                  <ScrollView horizontal pagingEnabled showsHorizontalScrollIndicator={false}
                    onScroll={(e) => setPhotoIndex(Math.round(e.nativeEvent.contentOffset.x / SCREEN_WIDTH))}
                    scrollEventThrottle={16}>
                    {photos.map((p, i) => (
                      <TouchableOpacity key={p + i} onPress={() => setZoomPhoto(true)} activeOpacity={0.9}>
                        <Image source={{ uri: photoUrl(p) }} style={[styles.detailPhoto, { width: SCREEN_WIDTH }]} resizeMode="cover" />
                      </TouchableOpacity>
                    ))}
                  </ScrollView>
                  <View style={styles.photoCount}>
                    <Text style={styles.photoCountText}>{photoIndex + 1} of {photos.length}</Text>
                  </View>
                </View>
              );
            })()}
              {selected && (
                <View style={styles.detailBody}>
                  <View style={styles.row1}>
                    <Text style={styles.detailTitle}>{selected.title}</Text>
                    <Text style={styles.price}>{formatPrice(selected.price)}{selected.is_obo ? ' OBO' : ''}</Text>
                  </View>
                  {selected.seller_has_rig ? (
                    <Text style={styles.sellerLink} onPress={() => openSellerRig(selected)}>
                      {selected.seller_name}{selected.seller_verified && <Text style={styles.verifiedBadge}> ✓ Verified</Text>}
                    </Text>
                  ) : (
                    <Text style={styles.meta}>{selected.seller_name}{selected.seller_verified && <Text style={styles.verifiedBadge}> ✓ Verified</Text>}</Text>
                  )}
                  <Text style={styles.meta}>
                    {timeAgo(selected.created_at)} · {selected.category}
                    {selected.is_sold ? ' · SOLD' : ''}
                  </Text>
                  {!!selected.accepts_trades && (
                    <View style={styles.tradeBadge}><Text style={styles.tradeBadgeText}>Open to trades</Text></View>
                  )}
                  {!!selected.condition && (
                    <View style={styles.condBadge}><Text style={styles.condBadgeText}>{selected.condition}</Text></View>
                  )}
                  <Text style={styles.contactLabel}>CONTACT</Text>
                  <Text style={styles.contactInfo}>{selected.contact_info}</Text>
                  {!isMineSelected && (<>
                  <TouchableOpacity style={styles.reportBtn} onPress={() => { setReportReason('Scam'); setReportNote(''); setShowReport(true); }}>
                    <Text style={styles.reportBtnText}>Report this listing</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={styles.messageBtn} onPress={() => messageSeller(selected)}>
                    <Text style={styles.messageBtnText}>Message Seller</Text>
                  </TouchableOpacity>
                  </>)}
                  {isMineSelected && (
                    <View style={styles.ownerBtns}>
                      {!selected.is_sold && (
                        <TouchableOpacity style={styles.editBtn} onPress={() => openEdit(selected)}>
                          <Text style={styles.editBtnText}>Edit</Text>
                        </TouchableOpacity>
                      )}
                      <TouchableOpacity style={styles.soldBtn} onPress={() => handleToggleSold(selected)}>
                        <Text style={styles.soldBtnText}>
                          {selected.is_sold ? 'Mark available' : 'Mark sold'}
                        </Text>
                      </TouchableOpacity>
                      <TouchableOpacity style={styles.deleteBtn} onPress={() => handleDelete(selected)}>
                        <Text style={styles.deleteBtnText}>Delete</Text>
                      </TouchableOpacity>
                    </View>
                  )}
                  <TouchableOpacity style={styles.editPriceBtn} onPress={() => { setPriceDraft(String(selected.price)); setShowPriceEdit(true); }}>
                      <Text style={styles.editPriceBtnText}>Edit price</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={styles.closeBtn} onPress={() => setSelected(null)}>
                    <Text style={styles.closeBtnText}>Close</Text>
                  </TouchableOpacity>
                </View>
              )}
            </ScrollView>
          </View>
        </View>
      </Modal>
      
      <Modal visible={showReport} animationType="slide" transparent
        onRequestClose={() => setShowReport(false)}>
        <View style={styles.modalOverlay}>
          <View style={styles.detailBox}>
            <View style={styles.detailBody}>
              <Text style={styles.detailTitle}>Report this listing</Text>
              <Text style={styles.flabel}>Reason</Text>
              <View style={styles.catWrap}>
                {REPORT_REASONS.map((r) => (
                  <TouchableOpacity key={r} style={[styles.chip, reportReason === r && styles.chipOn]}
                    onPress={() => setReportReason(r)}>
                    <Text style={[styles.chipText, reportReason === r && styles.chipTextOn]}>{r}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <Text style={styles.flabel}>Note (optional)</Text>
              <TextInput style={[styles.field, { marginHorizontal: 0 }]}
                placeholder="Anything moderators should know?"
                placeholderTextColor="#8e8e93" value={reportNote} onChangeText={setReportNote} />
              <TouchableOpacity style={[styles.postBtn, { marginHorizontal: 0 }]} onPress={handleReport} disabled={reporting}>
                <Text style={styles.postBtnText}>{reporting ? 'Sending…' : 'Submit report'}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.closeBtn} onPress={() => setShowReport(false)}>
                <Text style={styles.closeBtnText}>Cancel</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>

      <Modal visible={showPriceEdit} animationType="slide" transparent
        onRequestClose={() => setShowPriceEdit(false)}>
        <View style={styles.modalOverlay}>
          <View style={styles.detailBox}>
            <View style={styles.detailBody}>
              <Text style={styles.detailTitle}>Edit price</Text>
              <Text style={styles.flabel}>New price ($)</Text>
              <TextInput style={[styles.field, { marginHorizontal: 0 }]}
                placeholder="350" placeholderTextColor="#8e8e93"
                keyboardType="decimal-pad" value={priceDraft} onChangeText={setPriceDraft} />
              <TouchableOpacity style={[styles.postBtn, { marginHorizontal: 0 }]} onPress={handleSavePrice}>
                <Text style={styles.postBtnText}>Save price</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.closeBtn} onPress={() => setShowPriceEdit(false)}>
                <Text style={styles.closeBtnText}>Cancel</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>

      {/* Fullscreen photo zoom */}
      <Modal visible={zoomPhoto && !!selected} transparent animationType="fade"
        onRequestClose={() => setZoomPhoto(false)}>
        <TouchableOpacity style={styles.zoomBackdrop} activeOpacity={1} onPress={() => setZoomPhoto(false)}>
          <TouchableOpacity style={styles.zoomClose} onPress={() => setZoomPhoto(false)}>
            <Text style={styles.zoomCloseText}>✕</Text>
          </TouchableOpacity>
          {selected && (() => {
            const photos = (selected.photo_urls && selected.photo_urls.length
              ? selected.photo_urls : [selected.photo_url]).filter(Boolean);
            const current = photos[Math.min(photoIndex, photos.length - 1)];
            return current ? (
              <Image source={{ uri: photoUrl(current) }} style={styles.zoomImage} resizeMode="contain" />
            ) : null;
          })()}
        </TouchableOpacity>
      </Modal>

      {/* Create modal */}
      <Modal visible={showCreate} animationType="slide" transparent
        onRequestClose={() => setShowCreate(false)}>
        <View style={styles.modalOverlay}>
          <View style={styles.detailBox}>
            <ScrollView contentContainerStyle={{ paddingBottom: 8 }}>
            <Text style={styles.createTitle}>{editing ? 'Edit Listing' : 'New Listing'}</Text>
            {(() => {
              const existingPhotos = editing
                ? (editing.photo_urls && editing.photo_urls.length ? editing.photo_urls : [editing.photo_url]).filter(Boolean)
                : [];
              const total = existingPhotos.length + cPhotos.length;
              return (
                <>
                  <View style={styles.photoStrip}>
                    {existingPhotos.map((p, i) => (
                      <Image key={'existing' + i} source={{ uri: photoUrl(p) }} style={styles.thumb} resizeMode="cover" />
                    ))}
                    {cPhotos.map((uri, i) => (
                      <View key={'new' + i} style={styles.thumbWrap}>
                        <Image source={{ uri }} style={styles.thumb} resizeMode="cover" />
                        <TouchableOpacity style={styles.thumbX}
                          onPress={() => setCPhotos(cPhotos.filter((_, j) => j !== i))}>
                          <Text style={styles.thumbXText}>✕</Text>
                        </TouchableOpacity>
                      </View>
                    ))}
                    {total < 5 && (
                      <TouchableOpacity style={styles.addTile} onPress={takePhoto} activeOpacity={0.8}>
                        <Text style={styles.addTileCam}>📷</Text>
                        <Text style={styles.addTileText}>{total === 0 ? 'Take a photo' : 'Add photo'}</Text>
                      </TouchableOpacity>
                    )}
                  </View>
                  <Text style={styles.camNote}>{total} of 5 photos — 📷 camera only, no gallery uploads, so buyers know every listing is real.</Text>
                </>
              );
            })()}
              <Text style={styles.flabel}>Title</Text>
              <TextInput style={styles.field} placeholder="What are you selling?"
                placeholderTextColor="#8e8e93" value={cTitle} maxLength={120}
                onChangeText={(t) => { setCTitle(t); if (titleError) setTitleError(''); }} />
              {titleError ? <Text style={styles.titleError}>{titleError}</Text> : null}
              <Text style={styles.flabel}>Price</Text>
              <TextInput style={styles.field} placeholder="$ 0" placeholderTextColor="#8e8e93"
                value={cPrice} onChangeText={setCPrice} keyboardType="decimal-pad" />
              {priceHistory && (priceHistory.enough_data ? (
                <Text style={styles.priceHint}>Recent sales in {cCategory}: median {formatPrice(priceHistory.median)} · range {formatPrice(priceHistory.min)}–{formatPrice(priceHistory.max)} ({priceHistory.count} sold in the last 90 days)</Text>
              ) : (
                <Text style={styles.priceHint}>Not enough data yet</Text>
              ))}
              <Text style={styles.flabel}>Price options</Text>
              <View style={styles.catWrap}>
                <TouchableOpacity onPress={() => setCObo(!cObo)}
                  style={[styles.chip, cObo && styles.chipOn]}>
                  <Text style={[styles.chipText, cObo && styles.chipTextOn]}>Or best offer</Text>
                </TouchableOpacity>
                <TouchableOpacity onPress={() => setCTrades(!cTrades)}
                  style={[styles.chip, cTrades && styles.chipOn]}>
                  <Text style={[styles.chipText, cTrades && styles.chipTextOn]}>Open to trades</Text>
                </TouchableOpacity>
              </View>
              <Text style={styles.flabel}>Category</Text>
              <View style={styles.catWrap}>
                {MARKET_CATEGORIES.filter((c) => c !== 'All').map((c) => (
                  <TouchableOpacity key={c} style={[styles.chip, cCategory === c && styles.chipOn]}
                    onPress={() => setCCategory(c)}>
                    <Text style={[styles.chipText, cCategory === c && styles.chipTextOn]}>{c}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <Text style={styles.flabel}>Condition</Text>
              <View style={styles.catWrap}>
                {MARKET_CONDITIONS.map((c) => (
                  <TouchableOpacity key={c} onPress={() => { setCCondition(c); setConditionError(''); }}
                    style={[styles.chip, cCondition === c && styles.chipOn]}>
                    <Text style={[styles.chipText, cCondition === c && styles.chipTextOn]}>{c}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              {!!conditionError && <Text style={styles.conditionError}>{conditionError}</Text>}
              <Text style={styles.flabel}>Description</Text>
              <TextInput style={[styles.field, styles.fieldBig]} multiline maxLength={1000}
                placeholder="Condition, fitment, mileage, reason for selling…"
                placeholderTextColor="#8e8e93" value={cDesc} onChangeText={setCDesc} textAlignVertical="top" />
              <Text style={styles.flabel}>Contact info</Text>
              <TextInput style={styles.field} placeholder="Phone, Messenger, or however buyers reach you" maxLength={120}
                placeholderTextColor="#8e8e93" value={cContact} onChangeText={setCContact} />
              <TouchableOpacity style={[styles.postBtn, posting && { opacity: 0.6 }]}
                onPress={handlePost} disabled={posting} activeOpacity={0.85}>
                <Text style={styles.postBtnText}>{posting ? (editing ? 'Saving…' : 'Posting…') : (editing ? 'Save Changes' : 'Post Listing')}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.cancelBtn} onPress={() => { setShowCreate(false); resetCreate(); }}>
                <Text style={styles.cancelBtnText}>Cancel</Text>
              </TouchableOpacity>
            </ScrollView>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#121212' },
  marketHeader: { height: 150, overflow: 'hidden', backgroundColor: '#1e1e1e' },
  marketHeaderImg: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, width: '100%', height: '100%' },
  marketHeaderDim: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.35)' },
  marketHeaderTextWrap: { position: 'absolute', left: 25, bottom: 14 },
  marketHeaderTitle: { fontSize: 26, fontWeight: '900', color: '#fff', letterSpacing: 0.5, textShadowColor: 'rgba(0,0,0,0.8)', textShadowOffset: { width: 0, height: 1 }, textShadowRadius: 4 },
  marketSwitchHint: { position: 'absolute', top: 10, right: 12, fontSize: 10, color: 'rgba(255,255,255,0.65)', fontStyle: 'italic' },
  marketDots: { position: 'absolute', right: 12, bottom: 16, flexDirection: 'row' },
  marketDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: 'rgba(255,255,255,0.4)', marginLeft: 5 },
  marketDotActive: { backgroundColor: '#d4af37' },
  searchWrap: { paddingHorizontal: 18, paddingTop: 12, backgroundColor: '#1a1a1a', paddingBottom: 4 },
  search: { backgroundColor: '#2c2c2e', borderRadius: 12, padding: 12, paddingLeft: 16, color: '#fff', fontSize: 15 },
  chipScroll: { backgroundColor: '#1a1a1a', maxHeight: 52 },
  chips: { flexDirection: 'row', gap: 8, paddingHorizontal: 18, paddingVertical: 10, alignItems: 'center' },
  chip: { backgroundColor: '#2c2c2e', paddingVertical: 8, paddingHorizontal: 14, borderRadius: 18 },
  chipOn: { backgroundColor: '#d4af37' },
  chipText: { color: '#ccc', fontSize: 12.5, fontWeight: '600' },
  chipTextOn: { color: '#121212' },
  feed: { flex: 1 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24 },
  errorText: { color: '#e0e0e0', fontSize: 14, textAlign: 'center', marginBottom: 12 },
  retryBtn: { backgroundColor: '#d4af37', paddingVertical: 10, paddingHorizontal: 24, borderRadius: 20 },
  retryText: { color: '#121212', fontWeight: '700', fontSize: 14 },
  empty: { color: '#8e8e93', fontSize: 14, textAlign: 'center', marginTop: 40, paddingHorizontal: 32, lineHeight: 22 },
  card: { backgroundColor: '#1e1e1e', borderRadius: 14, marginHorizontal: 18, marginTop: 14, overflow: 'hidden', borderWidth: 1, borderColor: '#2a2a2c' },
  photo: { width: '100%', height: 190, backgroundColor: '#2c2c2e' },
  photoFallback: { alignItems: 'center', justifyContent: 'center' },
  photoEmoji: { fontSize: 52 },
  soldBanner: { position: 'absolute', top: 12, right: 0, backgroundColor: '#d4af37', paddingVertical: 4, paddingHorizontal: 14, borderTopLeftRadius: 8, borderBottomLeftRadius: 8 },
  soldText: { color: '#121212', fontWeight: '800', fontSize: 12 },
  cbody: { padding: 12, paddingBottom: 14 },
  row1: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 },
  title: { fontSize: 15.5, fontWeight: '700', color: '#fff', flex: 1 },
  price: { fontSize: 16, fontWeight: '800', color: '#d4af37' },
  meta: { color: '#8e8e93', fontSize: 12, marginTop: 3 },
  desc: { color: '#c9c9ce', fontSize: 13, marginTop: 7, lineHeight: 19 },
  sellerRow: { flexDirection: 'row', alignItems: 'center', marginTop: 10, gap: 9 },
  avatar: { width: 30, height: 30, borderRadius: 15, backgroundColor: '#d4af37', alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: '#121212', fontWeight: '800', fontSize: 13 },
  sname: { fontSize: 13, color: '#e6e6e6', fontWeight: '600', flex: 1 },
  mineTag: { color: '#8e8e93', fontSize: 12, fontStyle: 'italic' },
  priceHint: { color: '#8e8e93', fontSize: 12, marginHorizontal: 18, marginTop: 6 },
  verifiedBadge: { color: '#d4af37', fontWeight: '700' },
  editPriceBtn: { borderWidth: 1, borderColor: '#d4af37', borderRadius: 10, padding: 13, alignItems: 'center', marginTop: 14 },
  editPriceBtnText: { color: '#d4af37', fontWeight: '700', fontSize: 14 },
  heartBtn: { position: 'absolute', top: 8, left: 8, width: 32, height: 32, borderRadius: 16, backgroundColor: 'rgba(0,0,0,0.55)', alignItems: 'center', justifyContent: 'center' },
  heartText: { color: '#fff', fontSize: 17, lineHeight: 20 },
  heartTextOn: { color: '#d4af37' },
  watchRow: { marginHorizontal: 18, marginTop: 10 },
  watchToggle: { color: '#d4af37', fontWeight: '700', fontSize: 13 },
  savedRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginHorizontal: 18, marginTop: 10 },
  saveSearchBtn: { backgroundColor: '#d4af37', borderRadius: 10, paddingVertical: 9, paddingHorizontal: 14 },
  saveSearchText: { color: '#121212', fontWeight: '700', fontSize: 13 },
  savedToggle: { color: '#d4af37', fontWeight: '700', fontSize: 13 },
  savedItem: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginHorizontal: 18, marginTop: 8, backgroundColor: '#1e1e1e', borderWidth: 1, borderColor: '#2a2a2c', borderRadius: 10, padding: 12 },
  savedItemText: { color: '#e0e0e0', fontSize: 13, flex: 1 },
  savedDelete: { color: '#ff8a8a', fontWeight: '700', fontSize: 13 },
  reportBtn: { backgroundColor: '#d4af37', borderRadius: 10, padding: 13, alignItems: 'center', marginTop: 14 },
  reportBtnText: { color: '#121212', fontWeight: '700', fontSize: 14 },
  messageBtn: { backgroundColor: '#d4af37', borderRadius: 10, padding: 13, alignItems: 'center', marginTop: 14 },
  messageBtnText: { color: '#121212', fontWeight: '700', fontSize: 14 },
  sellerLink: { fontSize: 14, fontWeight: '600', color: '#d4af37', textDecorationLine: 'underline', marginTop: 2 },
  distText: { fontSize: 12, color: '#8e8e93', marginTop: 2 },
  locPrompt: { fontSize: 13, color: '#8e8e93', textAlign: 'center', marginVertical: 10 },
  tradeBadge: { alignSelf: 'flex-start', backgroundColor: '#d4af37', borderRadius: 8, paddingHorizontal: 8, paddingVertical: 2, marginTop: 4 },
  tradeBadgeText: { fontSize: 12, fontWeight: '600', color: '#121212' },
  conditionError: { color: '#c0392b', fontSize: 13, marginTop: 4, marginBottom: 8 },
  condBadge: { alignSelf: 'flex-start', backgroundColor: '#d4af37', borderRadius: 8, paddingHorizontal: 8, paddingVertical: 2, marginTop: 4 },
  condBadgeText: { fontSize: 12, fontWeight: '600', color: '#121212' },
  viewRow: { flexDirection: 'row', gap: 10, paddingHorizontal: 16, paddingVertical: 10, backgroundColor: '#1a1a1a' },
  viewBtn: { flex: 1, paddingVertical: 9, borderRadius: 20, borderWidth: 1, borderColor: '#3a3a3c', alignItems: 'center', backgroundColor: '#242426' },
  viewBtnOn: { backgroundColor: '#d4af37', borderColor: '#d4af37' },
  viewBtnText: { color: '#e8e8e8', fontWeight: '700', fontSize: 13.5 },
  viewBtnTextOn: { color: '#121212' },
  statusRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 5 },
  statusChip: { borderRadius: 9, paddingHorizontal: 8, paddingVertical: 2.5 },
  statusActive: { backgroundColor: '#1f3a24' },
  statusSold: { backgroundColor: '#4a3a10' },
  statusExpired: { backgroundColor: '#4a2323' },
  statusText: { color: '#ffffff', fontSize: 11, fontWeight: '800' },
  myMeta: { color: '#8e8e93', fontSize: 12 },
  repostBtn: { backgroundColor: '#d4af37', marginHorizontal: 12, marginBottom: 12, paddingVertical: 10, borderRadius: 10, alignItems: 'center' },
  repostBtnText: { color: '#121212', fontWeight: '800', fontSize: 14 },
  contactBtn: { borderWidth: 1, borderColor: '#d4af37', paddingVertical: 7, paddingHorizontal: 14, borderRadius: 16 },
  contactText: { color: '#d4af37', fontSize: 12.5, fontWeight: '700' },
  fab: { position: 'absolute', right: 20, bottom: 28, width: 58, height: 58, borderRadius: 29, backgroundColor: '#d4af37', alignItems: 'center', justifyContent: 'center', elevation: 6, shadowColor: '#d4af37', shadowOpacity: 0.35, shadowRadius: 10, shadowOffset: { width: 0, height: 4 } },
  fabText: { color: '#121212', fontSize: 30, fontWeight: '300', marginTop: -3 },
  modalOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.75)', justifyContent: 'flex-end' },
  detailBox: { backgroundColor: '#1e1e1e', borderTopLeftRadius: 20, borderTopRightRadius: 20, maxHeight: '92%', paddingTop: 8 },
  detailPhoto: { width: '100%', height: 260, borderTopLeftRadius: 20, borderTopRightRadius: 20, backgroundColor: '#2c2c2e' },
  zoomBackdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.92)', justifyContent: 'center', alignItems: 'center' },
  zoomImage: { width: '94%', height: '80%' },
  zoomClose: { position: 'absolute', top: 50, right: 20, zIndex: 2, width: 40, height: 40, borderRadius: 20, backgroundColor: 'rgba(212,175,55,0.9)', justifyContent: 'center', alignItems: 'center' },
  zoomCloseText: { color: '#121212', fontSize: 18, fontWeight: 'bold' },
  detailBody: { padding: 18, paddingBottom: 34 },
  detailTitle: { fontSize: 19, fontWeight: '800', color: '#fff', flex: 1 },
  detailDesc: { color: '#e0e0e0', fontSize: 14.5, lineHeight: 22, marginTop: 12 },
  contactLabel: { color: '#d4af37', fontSize: 12, fontWeight: '800', letterSpacing: 1, marginTop: 18 },
  contactInfo: { color: '#fff', fontSize: 15, fontWeight: '600', marginTop: 6, backgroundColor: '#2c2c2e', borderRadius: 10, padding: 12 },
  ownerBtns: { flexDirection: 'row', gap: 10, marginTop: 18 },
  soldBtn: { flex: 1, backgroundColor: '#2c2c2e', borderRadius: 10, padding: 13, alignItems: 'center' },
  soldBtnText: { color: '#d4af37', fontWeight: '700', fontSize: 14 },
  deleteBtn: { flex: 1, backgroundColor: 'transparent', borderWidth: 1, borderColor: '#5a2a2a', borderRadius: 10, padding: 13, alignItems: 'center' },
  deleteBtnText: { color: '#ff8a8a', fontWeight: '700', fontSize: 14 },
  photoStrip: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, marginHorizontal: 18, marginTop: 4 },
  thumbWrap: { position: 'relative' },
  thumb: { width: 76, height: 76, borderRadius: 10, backgroundColor: '#2c2c2e' },
  thumbX: { position: 'absolute', top: -6, right: -6, width: 22, height: 22, borderRadius: 11, backgroundColor: '#5a2a2a', alignItems: 'center', justifyContent: 'center' },
  thumbXText: { color: '#ff8a8a', fontSize: 11, fontWeight: '800' },
  addTile: { width: 76, height: 76, borderRadius: 10, borderWidth: 2, borderStyle: 'dashed', borderColor: '#d4af37', alignItems: 'center', justifyContent: 'center', backgroundColor: '#1a1a1a' },
  addTileCam: { fontSize: 20 },
  addTileText: { color: '#d4af37', fontWeight: '700', fontSize: 10.5, marginTop: 2, textAlign: 'center' },
  photoCount: { position: 'absolute', right: 14, bottom: 12, backgroundColor: 'rgba(0,0,0,0.65)', borderRadius: 12, paddingHorizontal: 10, paddingVertical: 4 },
  photoCountText: { color: '#fff', fontSize: 12.5, fontWeight: '700' },
  editBtn: { flex: 1, backgroundColor: '#2c2c2e', borderRadius: 10, padding: 13, alignItems: 'center' },
  editBtnText: { color: '#fff', fontWeight: '700', fontSize: 14 },
  titleError: { color: '#ff8a8a', fontSize: 13, marginHorizontal: 18, marginTop: 6 },
  closeBtn: { backgroundColor: '#d4af37', borderRadius: 10, padding: 14, alignItems: 'center', marginTop: 14 },
  closeBtnText: { color: '#121212', fontWeight: '800', fontSize: 15 },
  createTitle: { color: '#fff', fontSize: 20, fontWeight: '800', padding: 18, paddingBottom: 6 },
  photoBox: { marginHorizontal: 18, borderWidth: 2, borderStyle: 'dashed', borderColor: '#d4af37', borderRadius: 14, height: 170, alignItems: 'center', justifyContent: 'center', backgroundColor: '#1a1a1a', overflow: 'hidden' },
  photoBoxCam: { fontSize: 34 },
  photoBoxT1: { color: '#d4af37', fontWeight: '700', fontSize: 14, marginTop: 6 },
  photoBoxT2: { color: '#8e8e93', fontSize: 12, marginTop: 2 },
  camNote: { color: '#d4af37', fontSize: 12, marginTop: 6, marginBottom: 4 },
  photoPreview: { width: '100%', height: '100%' },
  flabel: { color: '#d4af37', fontSize: 12.5, fontWeight: '700', marginHorizontal: 18, marginTop: 14, marginBottom: 6, textTransform: 'uppercase', letterSpacing: 0.6 },
  field: { marginHorizontal: 18, backgroundColor: '#2c2c2e', borderRadius: 10, padding: 13, color: '#fff', fontSize: 14.5 },
  fieldBig: { height: 96, textAlignVertical: 'top' },
  catWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginHorizontal: 18 },
  postBtn: { marginHorizontal: 18, marginTop: 20, backgroundColor: '#d4af37', borderRadius: 12, padding: 16, alignItems: 'center' },
  postBtnText: { color: '#121212', fontWeight: '800', fontSize: 16 },
  cancelBtn: { marginHorizontal: 18, marginTop: 10, marginBottom: 26, padding: 12, alignItems: 'center' },
  cancelBtnText: { color: '#8e8e93', fontWeight: '600', fontSize: 14 },
});
