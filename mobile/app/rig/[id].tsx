import React, { useState, useEffect } from 'react';
import { View, Text, StyleSheet, ScrollView, Image, ActivityIndicator, TouchableOpacity, Modal, FlatList, Linking } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { API_URL } from '../config.js';
import { getAuthHeaders } from '../auth.js';
import { getInventory, giveDuck, getUserPond, proposeTrade, rarityColor, celebrateMilestones, getDuckCatalog } from '../duckApi.js';
import { listMarketplace, photoUrl } from '../marketApi.js';
import { showAlert } from '../themedAlert.js';
import DuckShowcase from '../DuckShowcase';
import { MOD_CATEGORIES } from '../modCategories.js';
import DuckIcon from '../DuckIcon';
import { platformById, validSocialLinks, normalizeSocialUrl, confirmOpenLink } from '../socialLinks.js';

// Helper function to safely format image URLs and bypass hardcoded local IPs
const getImageUrl = (imagePath: string) => {
  if (!imagePath) return null;
  
  if (imagePath.includes('http://192.168.')) {
    return imagePath.replace(/http:\/\/192\.168\.\d+\.\d+:\d+/, API_URL);
  }
  
  if (imagePath.startsWith('http')) return imagePath;
  return `${API_URL}/${imagePath.startsWith('/') ? imagePath.slice(1) : imagePath}`;
};

export default function PublicRigScreen() {
  const { id, preview } = useLocalSearchParams();
  const rigId = Array.isArray(id) ? id[0] : id;
  // Preview mode: the owner viewing their own profile as a visitor would see
  // it. Visitor actions (duck, trade, reactions) are hidden/disabled so the
  // owner can't act on their own profile from the preview.
  const isPreview = (Array.isArray(preview) ? preview[0] : preview) === '1';
  const router = useRouter();
  const [profile, setProfile] = useState(null);
  const [isPrivateLocked, setIsPrivateLocked] = useState(false);
  const [duckCount, setDuckCount] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [isDucking, setIsDucking] = useState(false);
  const [duckPickerVisible, setDuckPickerVisible] = useState(false);
  const [tradeModalVisible, setTradeModalVisible] = useState(false);
  const [inventory, setInventory] = useState([]);
  const [theirPond, setTheirPond] = useState(null);
  const [tradeOffer, setTradeOffer] = useState(null);
  const [tradeRequest, setTradeRequest] = useState(null);
  const [isTrading, setIsTrading] = useState(false);
  const [lightboxIndex, setLightboxIndex] = useState(null); // index into availablePhotos, null = closed
  const [photoReactions, setPhotoReactions] = useState({ counts: {}, mine: {} });
  const [listingsVisible, setListingsVisible] = useState(false);
  const [sellerListings, setSellerListings] = useState([]);
  const [loadingListings, setLoadingListings] = useState(false);
  const [catalog, setCatalog] = useState([]);

  const PHOTO_EMOJIS = [
    { key: 'like', emoji: '❤️' },
    { key: 'duck', emoji: '🦆' },
    { key: 'jeep', emoji: '🚙' },
    { key: 'wave', emoji: '👋' },
  ];

  const fetchPhotoReactions = async () => {
    try {
      const response = await fetch(`${API_URL}/users/${rigId}/photos/reactions`, {
        headers: await getAuthHeaders(),
      });
      if (response.ok) {
        setPhotoReactions(await response.json());
      }
    } catch (error) {
      console.error('Failed to load photo reactions:', error);
    }
  };

  const togglePhotoReaction = async (slotIndex, emojiKey) => {
    try {
      const response = await fetch(`${API_URL}/users/${rigId}/photos/${slotIndex}/react`, {
        method: 'POST',
        headers: await getAuthHeaders(),
        body: JSON.stringify({ emoji: emojiKey }),
      });
      if (response.ok) {
        const data = await response.json();
        setPhotoReactions((prev) => ({
          counts: { ...prev.counts, [slotIndex]: data.counts },
          mine: { ...prev.mine, [slotIndex]: data.mine },
        }));
        celebrateMilestones(data.milestones_completed);
      }
    } catch (error) {
      console.error('Failed to react to photo:', error);
    }
  };

  useEffect(() => {
    const fetchProfile = async () => {
      try {
        const response = await fetch(`${API_URL}/users/${id}/profile`, {
          headers: await getAuthHeaders()
        });
        if (response.ok) {
          const data = await response.json();
          setProfile(data);
          setDuckCount(data.settings?.duckCount || 0);
        } else if (response.status === 403) {
          // Story 1.8: a private rig shows its locked state, never its data.
          try {
            const err = await response.json();
            if (err && err.detail === "This rig profile is private") {
              setIsPrivateLocked(true);
            }
          } catch {
            // Any other 403 falls through to the not-found screen.
          }
        }
      } catch (error) {
        console.error("Failed to load profile:", error);
      } finally {
        setIsLoading(false);
      }
    };

    if (id) {
      fetchProfile();
      fetchPhotoReactions();
      getDuckCatalog().then(setCatalog).catch(() => {});
    }
  }, [id]);

  // Featured-duck showcase tap: open this user's full pond.
  const openTheirPond = () => {
    router.push({ pathname: '/pond/[userId]', params: { userId: String(rigId), name: ownerName, coverPhoto: coverPhoto || '' } });
  };

  const openDuckPicker = async () => {
    try {
      const inv = await getInventory();
      if (inv.length === 0) {
        showAlert("No ducks", "You're out of ducks! Claim a drop on the map or trade with someone.");
        return;
      }
      setInventory(inv);
      setDuckPickerVisible(true);
    } catch (error) {
      console.error("Inventory error:", error);
      showAlert("Error", "Could not load your ducks.");
    }
  };

  const handleGiveDuck = async (duckTypeId) => {
    if (isDucking) return;
    setIsDucking(true);
    try {
      const data = await giveDuck(rigId, duckTypeId);
      setDuckCount(data.recipient_duck_count);
      setDuckPickerVisible(false);
      showAlert("🦆 Ducked!", "Your duck has been delivered.");
      celebrateMilestones(data.milestones_completed);
    } catch (error) {
      console.error("Duck error:", error);
      showAlert("Error", error.message || "Could not duck this rig.");
    } finally {
      setIsDucking(false);
    }
  };

  const openTradeModal = async () => {
    try {
      const [inv, pond] = await Promise.all([getInventory(), getUserPond(rigId)]);
      setInventory(inv);
      setTheirPond(pond);
      setTradeOffer(null);
      setTradeRequest(null);
      setTradeModalVisible(true);
    } catch (error) {
      console.error("Trade modal error:", error);
      showAlert("Error", "Could not load trade data.");
    }
  };

  const handleProposeTrade = async () => {
    if (!tradeOffer || !tradeRequest || isTrading) return;
    setIsTrading(true);
    try {
      await proposeTrade({
        recipient_id: parseInt(rigId, 10),
        offered_duck_type_id: tradeOffer.duck.id,
        offered_qty: 1,
        requested_duck_type_id: tradeRequest.duck.id,
        requested_qty: 1,
      });
      setTradeModalVisible(false);
      showAlert("Trade proposed!", "They'll see it in their Ducks tab.");
    } catch (error) {
      showAlert("Error", error.message || "Could not propose trade.");
    } finally {
      setIsTrading(false);
    }
  };

  if (isLoading) {
    return (
      <View style={[styles.container, { justifyContent: 'center', alignItems: 'center' }]}>
        <ActivityIndicator size="large" color="#d4af37" />
      </View>
    );
  }

  if (isPrivateLocked) {
    return (
      <View style={[styles.container, { justifyContent: 'center', alignItems: 'center' }]}>
        <Text style={{ fontSize: 40 }}>🔒</Text>
        <Text style={{ color: '#d4af37', fontSize: 18, marginTop: 12, textAlign: 'center' }}>This rig profile is private</Text>
        <TouchableOpacity onPress={() => router.back()} style={{ marginTop: 20 }}>
          <Text style={{ color: '#d4af37', fontSize: 18 }}>Go Back</Text>
        </TouchableOpacity>
      </View>
    );
  }

  if (!profile) {
    return (
      <View style={[styles.container, { justifyContent: 'center', alignItems: 'center' }]}>
        <Text>User not found.</Text>
        <TouchableOpacity onPress={() => router.back()} style={{ marginTop: 20 }}>
          <Text style={{ color: '#d4af37', fontSize: 18 }}>Go Back</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const settings = profile.settings || {};
  const ownerName = settings.ownerName || 'Fellow Jeeper';
  const vehicleTitle = settings.vehicleTitle || 'Unknown Rig';
  const specs = settings.specs || { engine: 'N/A', wheels: 'N/A', interior: 'N/A' };
  // Story 1.4: peer view renders the same structured mods, read-only.
  // No Add Mod action exists here — that is the permission boundary.
  const rawMods = settings.mods;
  const peerModItems: { id: string; category: string; name: string }[] = Array.isArray(rawMods)
    ? rawMods.filter((m: any) => m && typeof m.name === 'string')
    : (typeof rawMods === 'string' && rawMods ? [{ id: 'legacy', category: 'Other', name: rawMods }] : []);
  const peerGroupedMods = (() => {
    const groups: Record<string, typeof peerModItems> = {};
    for (const item of peerModItems) {
      const cat = MOD_CATEGORIES.includes(item.category) ? item.category : 'Other';
      (groups[cat] = groups[cat] || []).push(item);
    }
    return MOD_CATEGORIES.filter((c) => groups[c]).map((c) => [c, groups[c]] as const);
  })();
  const photos = settings.photos || [];
  const coverPhoto = settings.coverPhoto || null;
  const socialLinks = validSocialLinks(settings.socialLinks);
  const availablePhotos = photos.filter(Boolean); // non-empty slots only, for the lightbox
  // Featured duck showcase: ids stored in settings, resolved against the catalog.
  const catalogById = {};
  catalog.forEach((d) => { catalogById[d.id] = d; });
  const showcaseDucks = (settings.showcaseDucks || [])
    .map((duckId) => catalogById[duckId])
    .filter(Boolean)
    .slice(0, 5);

  const openLightbox = (slotIndex) => {
    const idx = availablePhotos.indexOf(photos[slotIndex]);
    if (idx >= 0) setLightboxIndex(idx);
  };

  const formatPrice = (p) => {
    const n = Number(p);
    if (!n) return 'Free';
    return `$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  };

  const openListings = async () => {
    setListingsVisible(true);
    setLoadingListings(true);
    try {
      const data = await listMarketplace({ sellerId: rigId, includeSold: true, limit: 50 });
      setSellerListings(data.listings || []);
    } catch (e) {
      console.error('Failed to load seller listings:', e);
      setSellerListings([]);
    } finally {
      setLoadingListings(false);
    }
  };

  const openListingInMarket = (item) => {
    setListingsVisible(false);
    router.push({ pathname: '/(tabs)/market', params: { listingId: String(item.id) } });
  };

  return (
    <View style={styles.container}>
    <ScrollView style={{ flex: 1 }}>
      {isPreview && (
        <View style={styles.previewBanner}>
          <Text style={styles.previewBannerText}>👁 Preview — this is what other Jeepers see on your profile</Text>
        </View>
      )}
      {coverPhoto ? (
        <>
          <View style={styles.coverWrap}>
            <Image
              source={{
                uri: getImageUrl(coverPhoto),
                headers: {
                  'ngrok-skip-browser-warning': 'true',
                  'User-Agent': 'JtapApp/1.0'
                }
              }}
              style={styles.coverImg}
            />
            <View style={styles.coverDim} />
            <View style={styles.coverTopRow}>
              <TouchableOpacity onPress={() => router.back()} style={styles.coverBackBtn}>
                <Text style={styles.coverBackText}>‹ Back</Text>
              </TouchableOpacity>
              {!isPreview && (
                <TouchableOpacity
                  style={[styles.duckBtn, isDucking && { opacity: 0.6 }]}
                  onPress={openDuckPicker}
                  disabled={isDucking}
                >
                  <Text style={styles.duckBtnIcon}>🦆</Text>
                  <Text style={styles.duckBtnCount}>{duckCount}</Text>
                </TouchableOpacity>
              )}
            </View>
            <View style={styles.coverTitleWrap}>
              <DuckShowcase ducks={showcaseDucks} onPress={openTheirPond} />
              <Text style={styles.coverTitle}>{ownerName}'s Rig</Text>
              <Text style={styles.coverSubtitle}>{vehicleTitle}</Text>
              {socialLinks.length > 0 && (
                <View style={styles.socialRow}>
                  {socialLinks.map((l) => (
                    <TouchableOpacity
                      key={l.platform}
                      style={styles.socBtn}
                      onPress={() => confirmOpenLink(l.url, platformById(l.platform).name)}
                    >
                      <Image source={platformById(l.platform).icon} style={styles.socImg} />
                    </TouchableOpacity>
                  ))}
                </View>
              )}
            </View>
          </View>
          <View style={styles.coverTradeWrap}>
            {!isPreview && (
              <TouchableOpacity style={styles.tradeBtn} onPress={openTradeModal}>
                <Text style={styles.tradeBtnText}>⇄ Propose Duck Trade</Text>
              </TouchableOpacity>
            )}
            <TouchableOpacity style={[styles.tradeBtn, { marginTop: 8 }]} onPress={openListings}>
              <Text style={styles.tradeBtnText}>🏷️ Marketplace listings</Text>
            </TouchableOpacity>
          </View>
        </>
      ) : (
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.back()} style={styles.backBtn}>
          <Text style={styles.backBtnText}>Back</Text>
        </TouchableOpacity>
        
        <View style={styles.headerRow}>
          <View style={{ flex: 1 }}>
            <DuckShowcase ducks={showcaseDucks} onPress={openTheirPond} />
            <Text style={styles.title}>{ownerName}'s Rig</Text>
            <Text style={styles.subtitle}>{vehicleTitle}</Text>
            {socialLinks.length > 0 && (
              <View style={styles.socialRow}>
                {socialLinks.map((l) => (
                  <TouchableOpacity
                    key={l.platform}
                    style={styles.socBtn}
                    onPress={() => confirmOpenLink(l.url, platformById(l.platform).name)}
                  >
                    <Image source={platformById(l.platform).icon} style={styles.socImg} />
                  </TouchableOpacity>
                ))}
              </View>
            )}
          </View>

          {/* Duck Button */}
          {!isPreview && (
            <TouchableOpacity 
              style={[styles.duckBtn, isDucking && { opacity: 0.6 }]} 
              onPress={openDuckPicker}
              disabled={isDucking}
            >
              <Text style={styles.duckBtnIcon}>🦆</Text>
              <Text style={styles.duckBtnCount}>{duckCount}</Text>
            </TouchableOpacity>
          )}
        </View>

        {/* Propose Trade Button */}
        {!isPreview && (
          <TouchableOpacity style={styles.tradeBtn} onPress={openTradeModal}>
            <Text style={styles.tradeBtnText}>⇄ Propose Duck Trade</Text>
          </TouchableOpacity>
        )}

        {/* Seller's marketplace listings */}
        <TouchableOpacity style={[styles.tradeBtn, { marginTop: 8 }]} onPress={openListings}>
          <Text style={styles.tradeBtnText}>🏷️ Marketplace listings</Text>
        </TouchableOpacity>
      </View>
      )}

      <View style={styles.photoGrid}>
        {[0, 1, 2, 3].map((i) => (
          <View key={i} style={styles.photoBox}>
            {photos[i] ? (
              <>
                <TouchableOpacity onPress={() => openLightbox(i)} activeOpacity={0.85} style={{ width: '100%', height: '100%' }}>
                  <Image 
                    source={{ 
                      uri: getImageUrl(photos[i]),
                      headers: { 
                        'ngrok-skip-browser-warning': 'true',
                        'User-Agent': 'JtapApp/1.0'
                      }
                    }} 
                    style={styles.photo} 
                  />
                </TouchableOpacity>
                <View style={styles.photoReactionBar}>
                  {PHOTO_EMOJIS.map(({ key, emoji }) => {
                    const count = photoReactions.counts?.[i]?.[key] || 0;
                    const isMine = (photoReactions.mine?.[i] || []).includes(key);
                    return (
                      <TouchableOpacity
                        key={key}
                        style={[styles.photoReactBtn, isMine && styles.photoReactBtnActive]}
                        onPress={() => togglePhotoReaction(i, key)}
                        disabled={isPreview}
                      >
                        <Text style={styles.photoReactText}>
                          {emoji}{count > 0 ? ` ${count}` : ''}
                        </Text>
                      </TouchableOpacity>
                    );
                  })}
                </View>
              </>
            ) : (
              <Text style={styles.photoPlaceholder}>No Photo</Text>
            )}
          </View>
        ))}
      </View>

      {/* Fullscreen photo lightbox */}
      <Modal
        visible={lightboxIndex !== null}
        transparent={true}
        animationType="fade"
        onRequestClose={() => setLightboxIndex(null)}
      >
        <TouchableOpacity
          style={styles.lightboxBackdrop}
          activeOpacity={1}
          onPress={() => setLightboxIndex(null)}
        >
          <TouchableOpacity style={styles.lightboxClose} onPress={() => setLightboxIndex(null)}>
            <Text style={styles.lightboxCloseText}>✕</Text>
          </TouchableOpacity>
          {lightboxIndex !== null && availablePhotos[lightboxIndex] && (
            <Image
              source={{
                uri: getImageUrl(availablePhotos[lightboxIndex]),
                headers: {
                  'ngrok-skip-browser-warning': 'true',
                  'User-Agent': 'JtapApp/1.0'
                }
              }}
              style={styles.lightboxImage}
              resizeMode="contain"
            />
          )}
          <Text style={styles.lightboxCounter}>
            {(lightboxIndex ?? 0) + 1} / {availablePhotos.length}
          </Text>
          {availablePhotos.length > 1 && (
            <>
              <TouchableOpacity
                style={[styles.lightboxNav, styles.lightboxPrev]}
                onPress={() => setLightboxIndex((lightboxIndex + availablePhotos.length - 1) % availablePhotos.length)}
              >
                <Text style={styles.lightboxNavText}>‹</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.lightboxNav, styles.lightboxNext]}
                onPress={() => setLightboxIndex((lightboxIndex + 1) % availablePhotos.length)}
              >
                <Text style={styles.lightboxNavText}>›</Text>
              </TouchableOpacity>
            </>
          )}
        </TouchableOpacity>
      </Modal>

      {/* Seller's marketplace listings */}
      <Modal
        visible={listingsVisible}
        transparent={true}
        animationType="slide"
        onRequestClose={() => setListingsVisible(false)}
      >
        <View style={styles.listingsOverlay}>
          <View style={styles.listingsBox}>
            <Text style={styles.listingsTitle}>{ownerName}'s listings</Text>
            {loadingListings ? (
              <ActivityIndicator size="large" color="#d4af37" style={{ marginVertical: 30 }} />
            ) : sellerListings.length === 0 ? (
              <Text style={styles.listingsEmpty}>No marketplace listings yet.</Text>
            ) : (
              <FlatList
                data={sellerListings}
                keyExtractor={(item) => String(item.id)}
                renderItem={({ item }) => (
                  <TouchableOpacity style={styles.listingRow} onPress={() => openListingInMarket(item)} activeOpacity={0.8}>
                    {photoUrl(item.photo_url) ? (
                      <Image source={{ uri: photoUrl(item.photo_url) }} style={styles.listingThumb} resizeMode="cover" />
                    ) : (
                      <View style={styles.listingThumb} />
                    )}
                    <View style={{ flex: 1 }}>
                      <Text style={styles.listingTitle} numberOfLines={1}>{item.title}</Text>
                      <Text style={styles.listingMeta}>
                        {formatPrice(item.price)} · {item.category}{item.is_sold ? ' · SOLD' : ''}
                      </Text>
                    </View>
                    <Text style={styles.listingGo}>›</Text>
                  </TouchableOpacity>
                )}
              />
            )}
            <TouchableOpacity style={styles.listingsCloseBtn} onPress={() => setListingsVisible(false)}>
              <Text style={styles.listingsCloseText}>Close</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>
      
      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Vehicle Specs</Text>
        {Object.keys(specs).map((key) => (
          <View style={styles.specRow} key={key}>
            <Text style={styles.specLabel}>{key.charAt(0).toUpperCase() + key.slice(1)}</Text>
            <Text style={styles.specValue}>{specs[key]}</Text>
          </View>
        ))}
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>Active Mods & Gear</Text>
        {peerGroupedMods.length === 0 ? (
          <Text style={styles.modText}>No mods listed.</Text>
        ) : (
          peerGroupedMods.map(([category, items]) => (
            <View key={category} style={styles.modGroup}>
              <Text style={styles.modGroupTitle}>{category}</Text>
              {items.map((item) => (
                <Text key={item.id} style={styles.modText}>• {item.name}</Text>
              ))}
            </View>
          ))
        )}
      </View>
    </ScrollView>

    {/* Duck picker modal */}
    <Modal visible={duckPickerVisible} transparent animationType="slide" onRequestClose={() => setDuckPickerVisible(false)}>
      <View style={styles.modalOverlay}>
        <View style={styles.modalBox}>
          <Text style={styles.modalTitle}>Pick a duck to give</Text>
          <FlatList
            data={inventory}
            keyExtractor={(item) => item.duck.id.toString()}
            renderItem={({ item }) => (
              <TouchableOpacity
                style={[styles.duckRow, { borderColor: rarityColor(item.duck.rarity) }]}
                onPress={() => handleGiveDuck(item.duck.id)}
                disabled={isDucking}
              >
                <Text style={styles.duckRowEmoji}>{item.duck.emoji}</Text>
                <View style={{ flex: 1 }}>
                  <Text style={styles.duckRowName}>{item.duck.name}</Text>
                  <Text style={[styles.duckRowRarity, { color: rarityColor(item.duck.rarity) }]}>{item.duck.rarity}</Text>
                </View>
                <Text style={styles.duckRowCount}>×{item.count}</Text>
              </TouchableOpacity>
            )}
          />
          <TouchableOpacity style={styles.modalClose} onPress={() => setDuckPickerVisible(false)}>
            <Text style={styles.modalCloseText}>Cancel</Text>
          </TouchableOpacity>
        </View>
      </View>
    </Modal>

    {/* Trade proposal modal */}
    <Modal visible={tradeModalVisible} transparent animationType="slide" onRequestClose={() => setTradeModalVisible(false)}>
      <View style={styles.modalOverlay}>
        <View style={styles.modalBox}>
          <Text style={styles.modalTitle}>Propose a trade</Text>
          <Text style={styles.modalLabel}>You offer:</Text>
          <ScrollView horizontal style={styles.pickRow} showsHorizontalScrollIndicator={false}>
            {inventory.map((item) => (
              <TouchableOpacity
                key={item.duck.id}
                style={[styles.pickChip, tradeOffer?.duck.id === item.duck.id && styles.pickChipActive]}
                onPress={() => setTradeOffer(item)}
              >
                <DuckIcon duck={item.duck} size={40} />
                <Text style={styles.pickCount}>×{item.count}</Text>
              </TouchableOpacity>
            ))}
          </ScrollView>
          <Text style={styles.modalLabel}>You want (their pond):</Text>
          <ScrollView horizontal style={styles.pickRow} showsHorizontalScrollIndicator={false}>
            {(theirPond?.slots || []).filter((s) => s.unlocked && s.count > 0).map((slot) => (
              <TouchableOpacity
                key={slot.duck.id}
                style={[styles.pickChip, tradeRequest?.duck.id === slot.duck.id && styles.pickChipActive]}
                onPress={() => setTradeRequest(slot)}
              >
                <DuckIcon duck={slot.duck} size={40} />
                <Text style={styles.pickCount}>×{slot.count}</Text>
              </TouchableOpacity>
            ))}
            {(theirPond?.slots || []).filter((s) => s.unlocked && s.count > 0).length === 0 && (
              <Text style={styles.emptyNote}>They have no ducks to trade.</Text>
            )}
          </ScrollView>
          <TouchableOpacity
            style={[styles.proposeBtn, (!tradeOffer || !tradeRequest || isTrading) && { opacity: 0.5 }]}
            onPress={handleProposeTrade}
            disabled={!tradeOffer || !tradeRequest || isTrading}
          >
            <Text style={styles.proposeBtnText}>
              {tradeOffer && tradeRequest
                ? `Offer ${tradeOffer.duck.name} for ${tradeRequest.duck.name}`
                : 'Select both ducks'}
            </Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.modalClose} onPress={() => setTradeModalVisible(false)}>
            <Text style={styles.modalCloseText}>Cancel</Text>
          </TouchableOpacity>
        </View>
      </View>
    </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#121212' },
  previewBanner: { backgroundColor: '#1e1e1e', borderWidth: 1, borderColor: '#d4af37', borderRadius: 8, paddingVertical: 10, paddingHorizontal: 12, marginHorizontal: 12, marginTop: 12, alignItems: 'center' },
  previewBannerText: { color: '#d4af37', fontWeight: 'bold', textAlign: 'center' },
  coverWrap: { height: 264 },
  coverImg: { width: '100%', height: '100%' },
  coverDim: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: 'rgba(0,0,0,0.15)' },
  coverTopRow: { position: 'absolute', top: 0, left: 0, right: 0, flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingHorizontal: 12, paddingTop: 50 },
  coverBackBtn: { backgroundColor: 'rgba(0,0,0,0.55)', borderWidth: 1, borderColor: '#d4af37', paddingVertical: 8, paddingHorizontal: 14, borderRadius: 8 },
  coverBackText: { color: '#fff', fontSize: 15, fontWeight: 'bold' },
  coverTitleWrap: { position: 'absolute', left: 16, right: 16, bottom: 14 },
  coverTitle: { fontSize: 26, fontWeight: '900', color: '#ffffff', letterSpacing: 1, textShadowColor: 'rgba(0,0,0,0.85)', textShadowOffset: { width: 0, height: 2 }, textShadowRadius: 6 },
  coverSubtitle: { fontSize: 15, color: '#d4af37', marginTop: 4, fontWeight: '600', textShadowColor: 'rgba(0,0,0,0.85)', textShadowOffset: { width: 0, height: 1 }, textShadowRadius: 4 },
  coverTradeWrap: { paddingHorizontal: 15, paddingTop: 4 },
  header: { padding: 25, paddingTop: 50, backgroundColor: '#1a1a1a' },
  backBtn: { marginBottom: 15, backgroundColor: '#d4af37', paddingVertical: 8, paddingHorizontal: 16, borderRadius: 8, alignSelf: 'flex-start' },
  backBtnText: { color: '#121212', fontSize: 16, fontWeight: 'bold' },
  headerRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  title: { fontSize: 26, fontWeight: '900', color: '#ffffff', letterSpacing: 1 },
  subtitle: { fontSize: 15, color: '#d4af37', marginTop: 4, fontWeight: '600' },
  socialRow: { flexDirection: 'row', marginTop: 10 },
  socBtn: { width: 40, height: 40, borderRadius: 12, backgroundColor: 'rgba(30,30,30,0.85)', borderWidth: 1, borderColor: '#2c2c2e', justifyContent: 'center', alignItems: 'center', marginRight: 10 },
  socImg: { width: 22, height: 22, resizeMode: 'contain' },
  duckBtn: { 
    flexDirection: 'row', 
    alignItems: 'center', 
    backgroundColor: '#333333', 
    paddingHorizontal: 12, 
    paddingVertical: 8, 
    borderRadius: 20, 
    borderWidth: 1, 
    borderColor: '#ffeb3b' 
  },
  duckBtnIcon: { fontSize: 20, marginRight: 6 },
  duckBtnCount: { color: '#ffeb3b', fontWeight: 'bold', fontSize: 16 },
  photoGrid: { flexDirection: 'row', flexWrap: 'wrap', padding: 10, justifyContent: 'space-between' },
  photoBox: { width: '48%', height: 120, backgroundColor: '#2c2c2e', marginBottom: 10, borderRadius: 8, justifyContent: 'center', alignItems: 'center', overflow: 'hidden' },
  photoPlaceholder: { color: '#757575', fontWeight: '600' },
  photo: { width: '100%', height: '100%' },
  photoReactionBar: {
    position: 'absolute', bottom: 0, left: 0, right: 0,
    flexDirection: 'row', justifyContent: 'space-around', alignItems: 'center',
    backgroundColor: 'rgba(0,0,0,0.55)', paddingVertical: 4, paddingHorizontal: 2,
  },
  photoReactBtn: { paddingHorizontal: 5, paddingVertical: 3, borderRadius: 8 },
  photoReactBtnActive: { backgroundColor: 'rgba(212,175,55,0.4)' },
  photoReactText: { fontSize: 12, color: '#fff' },
  lightboxBackdrop: {
    flex: 1, backgroundColor: 'rgba(0,0,0,0.92)',
    justifyContent: 'center', alignItems: 'center',
  },
  lightboxImage: { width: '94%', height: '75%' },
  lightboxClose: {
    position: 'absolute', top: 50, right: 20, zIndex: 2,
    width: 40, height: 40, borderRadius: 20,
    backgroundColor: 'rgba(212,175,55,0.9)',
    justifyContent: 'center', alignItems: 'center',
  },
  lightboxCloseText: { color: '#121212', fontSize: 18, fontWeight: 'bold' },
  lightboxCounter: {
    position: 'absolute', bottom: 50, color: '#d4af37',
    fontSize: 14, fontWeight: '600',
  },
  lightboxNav: {
    position: 'absolute', top: '45%', zIndex: 2,
    width: 48, height: 64, justifyContent: 'center', alignItems: 'center',
    backgroundColor: 'rgba(30,30,30,0.7)', borderRadius: 10,
  },
  lightboxPrev: { left: 10 },
  lightboxNext: { right: 10 },
  lightboxNavText: { color: '#d4af37', fontSize: 36, fontWeight: 'bold', lineHeight: 40 },
  section: { marginHorizontal: 15, marginBottom: 15, padding: 20, backgroundColor: '#1e1e1e', borderRadius: 12, elevation: 3 },
  sectionTitle: { fontSize: 20, fontWeight: 'bold', color: '#fff', marginBottom: 15, borderBottomWidth: 1, borderBottomColor: '#2c2c2e', paddingBottom: 8 },
  specRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingVertical: 10 },
  specLabel: { fontSize: 16, color: '#aaa', flex: 1 },
  specValue: { fontSize: 16, fontWeight: '600', color: '#fff', flex: 2, textAlign: 'right' },
  modText: { fontSize: 16, paddingVertical: 6, color: '#ccc', lineHeight: 24 },
  modGroup: { marginBottom: 10 },
  modGroupTitle: { color: '#d4af37', fontSize: 15, fontWeight: '700', marginBottom: 2 },
  tradeBtn: { marginTop: 12, backgroundColor: '#2c2c2e', borderWidth: 1, borderColor: '#d4af37', paddingVertical: 10, borderRadius: 8, alignItems: 'center' },
  tradeBtnText: { color: '#d4af37', fontWeight: 'bold', fontSize: 15 },
  listingsOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.7)', justifyContent: 'flex-end' },
  listingsBox: { backgroundColor: '#1e1e1e', borderTopLeftRadius: 20, borderTopRightRadius: 20, paddingTop: 16, paddingHorizontal: 16, paddingBottom: 20, maxHeight: '85%', minHeight: 300 },
  listingsTitle: { color: '#fff', fontSize: 18, fontWeight: '800', marginBottom: 12, textAlign: 'center' },
  listingsEmpty: { color: '#888', fontSize: 14, textAlign: 'center', marginVertical: 30 },
  listingRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 10, borderBottomWidth: 1, borderBottomColor: '#2c2c2e' },
  listingThumb: { width: 56, height: 56, borderRadius: 10, backgroundColor: '#2c2c2e', marginRight: 12 },
  listingTitle: { color: '#fff', fontSize: 15, fontWeight: '600' },
  listingMeta: { color: '#888', fontSize: 12, marginTop: 3 },
  listingGo: { color: '#d4af37', fontSize: 22, marginLeft: 8 },
  listingsCloseBtn: { marginTop: 12, backgroundColor: '#2c2c2e', borderRadius: 10, padding: 12, alignItems: 'center' },
  listingsCloseText: { color: '#fff', fontSize: 15, fontWeight: '600' },
  modalOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.7)', justifyContent: 'flex-end' },
  modalBox: { backgroundColor: '#1e1e1e', borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 20, maxHeight: '80%' },
  modalTitle: { color: '#fff', fontSize: 20, fontWeight: 'bold', marginBottom: 15, textAlign: 'center' },
  modalLabel: { color: '#d4af37', fontWeight: '600', marginTop: 10, marginBottom: 8 },
  duckRow: { flexDirection: 'row', alignItems: 'center', backgroundColor: '#2c2c2e', borderRadius: 10, borderWidth: 1.5, padding: 12, marginBottom: 8 },
  duckRowEmoji: { fontSize: 32, marginRight: 12 },
  duckRowName: { color: '#fff', fontSize: 16, fontWeight: '600' },
  duckRowRarity: { fontSize: 12, textTransform: 'capitalize' },
  duckRowCount: { color: '#d4af37', fontWeight: 'bold', fontSize: 16 },
  modalClose: { marginTop: 12, padding: 12, alignItems: 'center' },
  modalCloseText: { color: '#888', fontSize: 16 },
  pickRow: { flexDirection: 'row', marginBottom: 6 },
  pickChip: { backgroundColor: '#2c2c2e', borderRadius: 12, borderWidth: 2, borderColor: 'transparent', padding: 10, marginRight: 8, alignItems: 'center', minWidth: 64 },
  pickChipActive: { borderColor: '#d4af37' },
  pickEmoji: { fontSize: 30 },
  pickCount: { color: '#d4af37', fontWeight: 'bold', fontSize: 12, marginTop: 4 },
  emptyNote: { color: '#757575', fontStyle: 'italic', padding: 10 },
  proposeBtn: { backgroundColor: '#d4af37', borderRadius: 10, padding: 14, alignItems: 'center', marginTop: 14 },
  proposeBtnText: { color: '#121212', fontWeight: 'bold', fontSize: 16 },
});