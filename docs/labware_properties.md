# Labware Properties VENUS Recognizes

A labware property is a named value stored with a carrier, rack or template. VENUS acts on the names below
(source: VENUS help, "Definition of labware properties", STAR and Vantage installs). Any other name is stored and returned but means
nothing to VENUS.

Read them with `get_labware_properties(labware_name)`, set them with `add_labware_property(labware_name,
property_name, property_value)`.

## Rules

- **The On column says whose help page lists the name:** `both`, `STAR` or `Vantage`. A Vantage uses the
  `MlStar` names too; only the tip eject X shifts start with `VStar`.
- **Names are case sensitive.** `MlStarCarWidthAsT` and `mlstarcarwidthast` are two different properties,
  and VENUS only recognizes the exact spelling. Copy the name from the tables.
- **Most numbers are in tenths of a millimetre.** The unit column says how to convert. `43` for
  `MlStarCarrierBarcodePos` is 4.3 mm.
- **Set the raw VENUS number, not the converted one:** 4.3 mm is set as `43`.
- **Flags are `1` (true) or `0` (false).** Set `1` or `0`, not `True` / `False` (those are stored as the text
  `"true"` / `"false"`).
- **A property that is not in the result is not defined** for that labware; VENUS then uses the default.
- **Changing these can change what the instrument does** (waste, tip pickup, barcode reading, gripping).
  Ask the user before setting an `MlStar` or `VStar` name. Whether a running session acts on a value changed this way
  has not been tested.

## Units

| Unit in the tables | Convert to | Example |
|---|---|---|
| 0.1 mm | divide by 10 for mm | `43` -> 4.3 mm |
| 0.1 mm/s | divide by 10 for mm/s | `1281` -> 128.1 mm/s |
| mm | already mm | `12.5` -> 12.5 mm |
| mm^3 | 1 mm^3 = 1 uL | `50000` -> 50 mL |
| T | deck tracks, 1 T = 22.5 mm | `6` -> 135 mm |
| deg | degrees; 360 = one revolution | `720` -> 2 revolutions |
| 0.01 incr | grip position in 0.01 increments | |

## Carrier properties (general)

| Name | Unit | Default | Range | Meaning | On |
|---|---|---|---|---|---|
| `MlStarCarWidthAsT` | T | - | 1+ | Carrier width in loading tracks | both |
| `MlStarCarrierBarcodePos` | 0.1 mm | 43 | 0-4700 | Rear of carrier to middle of the carrier barcode | both |
| `MlStarCarrierBarcodeWidth` | 0.1 mm | 85 | 1-999 | Read window of the carrier barcode | both |
| `MlStarBarcodeReadSpeed` | 0.1 mm/s | 1281 | 15-1600 | Barcode reading speed | both |
| `MlStarCarCountOfBCPos` | count | - | 0-32 | Barcode positions of cups or racks | both |
| `MlStarCarBCOrientation` | flag | 0 | 0, 1 | Barcode read direction: 0 vertical, 1 horizontal | both |
| `MlStarCarFirstBCPos` | 0.1 mm | - | 1-4700 | Rear of carrier to middle of the first barcode position | both |
| `MlStarCarRasterWidth` | 0.1 mm | - | 1-4700 | Middle of one barcode position to the middle of the next | both |
| `MlStarCarBCReadWidth` | 0.1 mm | - | 1-999 | Barcode read window | both |
| `MlStarCarIsRecognizable` | flag | 0 | 0, 1 | Carrier has a magnet | both |
| `MlStarCarIsLoadable` | flag | 0 | 0, 1 | Carrier is loadable | both |
| `MlStarCarIsAutoLoad` | flag | 0 | 0, 1 | Carrier is loadable with the autoload | both |
| `MlStarCarPosAreRecognizable` | flag | 0 | 0, 1 | Sample carriers with recognizable tubes only | both |
| `MlStarCarNoReadBarcode` | flag | 0 | 0, 1 | 1: read only the carrier barcode | both |
| `MlStarReadBarcodeOnPositions` | text | `""` | | Which barcode positions are read and the labware position each belongs to, e.g. `1=1;4=7;6=2.A1` (`2.A1` is A1 of rack 2 on a template). Semicolons, no spaces, no leading separator; position 1 is at the rear. Empty or missing: all are read | both |
| `MlStarCarLabelName` | text | carrier name | | Name shown in error dialogs | both |

## Carrier properties (special)

| Name | Unit | Default | Range | Meaning | On |
|---|---|---|---|---|---|
| `MlStarCarCalibrateX` | 0.1 mm | - | 0-30000 | Calibration hole: left margin of carrier to middle of the hole | both |
| `MlStarCarCalibrateY` | 0.1 mm | - | 0-6500 | Calibration hole: carrier front to middle of the hole | both |
| `MlStarCarCalibrateZ` | 0.1 mm | - | 0-3500 | Calibration hole: deck to top of the hole | both |
| `MlStarCarIsTemperated` | flag | 0 | 0, 1 | Incubator carrier | STAR |
| `MlStarCarIncubatorNumber` | number | - | 1, 2 | Incubation station | STAR |
| `MlStarCarOpenRasterMode` | flag | 0 | 0, 1 | 1: an HSL library sets and resets the barcode read positions | both |
| `MlStarCarOpenRasterBarcodePositions` | 0.1 mm, text | `""` | | Read positions of an irregular carrier, ascending, `;` separated, as many as `MlStarCarCountOfBCPos`, e.g. `733;1650;3585;3675;3765`. Empty or missing: ignored | both |
| `MlStarPunchCardGripYDelta` | 0.1 mm | - | +/- | Y offset from card center to the card gripper's grip position | STAR |

## Rack properties: waste

| Name | Unit | Default | Meaning | On |
|---|---|---|---|---|
| `MlStarIsDefaultWasteRack` | flag | 0 | Default waste (reusable positions). Needs `MlStarIsWasteRack` (channels: all positions at one X), `MlStarIsCore96WasteRack` (96 head: 96 positions, 9 mm) or `MlStarIsCore384WasteRack` (384 head: 384 positions, 4.5 mm) too. Of several, the largest `MlStarDefaultWasteVolume` wins, else the first | both |
| `MlStarIsWasteRack` | flag | 0 | Channels can eject tips / needles here | both |
| `MlStarIsXLWasteRack` | flag | 0 | 5 mL channels can eject tips here | both |
| `MlStarIsMagWasteRack` | flag | 0 | MagPip channels can eject tips here | Vantage |
| `MlStarIsLiquidWasteOnDefaultWasteRack` | flag | 0 | 1000 uL liquid waste on the default waste rack (needs default and waste rack flags; labware must overlap) | both |
| `MlStarIsXLLiquidWasteOnDefaultWasteRack` | flag | 0 | The same for 5 mL channels (needs default and XL waste rack flags) | both |
| `MlStarIsCore96WasteRack` | flag | 0 | 96 head can eject tips here | both |
| `MlStarIsCore384WasteRack` | flag | 0 | 384 head can eject tips here | both |
| `MlStarIsNanoWasteRack` | flag | 0 | May be used to flush the Nano Pipettor | STAR |
| `MlStarDefaultWasteVolume` | mm^3 | 0 | Waste volume, only used to choose the default waste | both |
| `MlStarIsDropWaste` | flag | 0 | Drop waste: tips are ejected without an X move | both |

## Rack properties: tips, needles and washing

| Name | Unit | Default | Meaning | On |
|---|---|---|---|---|
| `MlStarTipRack` | tip type | - | Channels can pick up this tip type (tip, needle or tool rack) | both |
| `MlStarXLTipRack` | tip type | - | 5 mL channels can pick up this tip type | both |
| `MlStarCore96TipRack` | tip type | - | 96 head can pick up this tip type | both |
| `MlStarCore384TipRack` | tip type | - | 384 head can pick up this tip type | both |
| `MlStarCore384TipRackFourToOneTip` | flag | - | Rocket Tips for the 384 head | both |
| `MlStarCore384TipRackMode96` | flag | - | 384 head may use the rack with a reduced pattern | both |
| `MlStarNeedleWashRack` | needle type | - | Needle type held in a washer rack | STAR |
| `MlStarWashStationNumber` | number | - | 1-3 wash station 1, 4-6 wash station 2 | STAR |
| `MlStarIsSpecialEject` | flag | 0 | Special tip eject movement; one such rack on the deck, for special racks only | STAR |
| `MlStarCore384SpecialEject` | flag | 0 | Special eject of the 384 head needle adapter / pin tool | both |
| `MlStarIsSpecialTipPickup` | flag | 0 | Keep a residual air volume at tip pickup | both |
| `MlStarIsCoreHeadSpecialTipPickup` | number | 0 | 0 normal; 1 aspirate air before pickup, blow out moving up (washer); 2 aspirate air before pickup, blow out later with a dispense mode 0 (blowout tip) | both |
| `MlStarIsCore96WashRack` | flag | - | Wash step with the 96 head | STAR |
| `MlStarIsCore384WashRack` | flag | - | Wash step with the 384 head | STAR |
| `MlStarIsNanoWashRack` | flag | - | Wash step with the Nano Pipettor | STAR |
| `MlStarCore96WashRack` | tip type | - | Tip type washed on the 96 washer | STAR |
| `MlStarCore384WashRack` | tip type | - | Tip type washed on the 384 washer | STAR |
| `MlStarPumpStationNumber` | number | - | Pump station node: 1 HW, 2 HU, 3 HV | STAR |
| `MlStarPumpUnitChamberNumber` | number | - | Dual chamber washer: 1 rear, 2 front | STAR |
| `MlStarIsCore384TipLifter` | flag | 0 | 384 head can lift one or two columns; needs `MlStarCore384TipLifterLiftUpDistance` | both |
| `MlStarCore384TipLifterLiftUpDistance` | 0.1 mm | - | How far the tip lifter moves columns up | both |
| `MlStarCore384TipLifterType` | number | 0 | 0 lifts columns, 1 lifts rows (rows cannot be used yet) | both |

## Rack properties: grips, teaching, cards and tubes

| Name | Unit | Default | Meaning | On |
|---|---|---|---|---|
| `MlStarCoReGripCheckPlateYDelta` | 0.1 mm | - | How far the CO-RE grip closes before the plate check | both |
| `MlStarCoReGripCheckPlateZDist` | 0.1 mm | - | How far the CO-RE grip moves up around the plate check | both |
| `MlStarIsCoReGripTool` | flag | 0 | Transport tool: 1000 uL channel CO-RE grip | both |
| `MlStarIsXlCoReGripTool` | flag | 0 | Transport tool: 5 mL channel CO-RE grip | both |
| `MlStarRackSTubeZDistance` | 0.1 mm | - | S-Tube top rim to the bayonet cap center, where the capper starts | STAR |
| `MlStarTeachingNeedlePosition` | position | - | Position with the teaching needle (above 0; needs `MlStarTipRack` or `MlStarXLTipRack`) | both |
| `MlStarIsGelCardPunchTool` | flag | - | Punches gel card foil | STAR |
| `MlStarIsGelCard` | flag | - | Gel card, transported and handled with the punch tool | STAR |
| `MlStarPunchCardType` | card type | - | Card type, matching the card gripper; needs `MlStarPunchCardGripYDelta` | STAR |
| `MlStarVacuTubeRack` | flag | - | Capped tube rack for the VacuTube channel | STAR |
| `MlStarVacuTubeStorage` | flag | - | Cap storage rack for the VacuTube channel | STAR |
| `MlStarVacuTubeWaste` | flag | - | Cap waste rack for the VacuTube channel | STAR |
| `MlStarPunchCardLiftUpDistance` | 0.1 mm | - | Card gripper travel above and into the puncher; overrides the step default | STAR |
| `MlStarAutoLysTubeToCapZDist` | 0.1 mm | - | AutoLys tube surface to top of cap | STAR |
| `MlStarAutoLysTubeLiftUpDist` | 0.1 mm | - | AutoLys lift & lock distance | STAR |
| `MlStarAutoLysTubeIsWaste` | flag | 0 | Waste for the AutoLys inner tube | STAR |
| `MlStarTubeTwisterTubeToCapZDist` | 0.1 mm | - | Tube Twister: tube surface to top of cap | STAR |
| `MlStarTubeTwisterTubeGetAngle` | deg | 0 | Angle used to get a labware (undefined: any) | STAR |
| `MlStarTubeTwisterTubePlaceAngle` | deg | 0 | Angle used to place a labware (undefined: current) | STAR |
| `MlStarTubeTwisterLabwareRotationDiameter` | 0.1 mm | 0 | Minimum raster to transport a labware, 1-6500; below 48 mm (no rotation) or 60 mm it is ignored | STAR |
| `MlStarTubeTwisterTubeScrewUnscrew` | flag | - | Unscrews / screws the cap; needs `MlStarTubeCapThreadPitch` and `MlStarTubeCapRevolution` | STAR |
| `MlStarMicronicsTubeToCapZDist` | 0.1 mm | - | Micronics tube surface to top of cap | STAR |
| `MlStarCapperDecapperModule` | number | - | Module 1-4 capper station 1, 5-8 station 2 | STAR |
| `MlStarTubeCapThreadPitch` | 0.1 mm | - | Thread pitch of the tube | STAR |
| `MlStarTubeCapRevolution` | deg | - | Rotation that fully unscrews the cap | STAR |
| `MlStarTubeToCapZDist` | mm | - | Container base to cap base (a decimal number, **mm, not 0.1 mm**) | STAR |
| `MLStarParam_kl` | counts | - | Obsolete. Squeeze position to remove a cap, 0-77000 | STAR |
| `MLStarParam_kl_Close` | counts | - | Obsolete. Squeeze position to replace a cap, 0-77000 | STAR |
| `MlStarCapOpenGripPos` | 0.01 incr | - | Open grip position for a cap | STAR |
| `MlStarCapCloseGripPos` | 0.01 incr | - | Close grip position for a cap | STAR |
| `MlStarDecapperCapOpenStrength` | 1-9 | - | Upper clamp strength while decapping | STAR |
| `MlStarDecapperCapCloseStrength` | 1-9 | - | Upper clamp strength while recapping | STAR |
| `MlStarDecapperVialOpenStrength` | 1-9 | - | Lower clamp strength holding the vial while decapping | STAR |
| `MlStarDecapperVialCloseStrength` | 1-9 | - | Lower clamp strength holding the vial while recapping | STAR |

## Template properties (puncher)

| Name | Unit | Default | Meaning | On |
|---|---|---|---|---|
| `MlStarPuncherFrameRear` | text | - | Deck site name of the rear puncher frame | STAR |
| `MlStarPuncherFrameFront` | text | - | Deck site name of the front puncher frame | STAR |
| `MlStarPuncherFrameWaste` | text | - | Deck site name of the puncher waste frame | STAR |
| `MlStarPuncherFrameFWXOffset` | not stated | - | X offset: front frame deck site to the firmware `+` mark (front left) | STAR |
| `MlStarPuncherFrameFWYOffset` | not stated | - | Y offset, the same | STAR |
| `MlStarPuncherXRightDistance` | not stated | 700 | Instrument zero to the rightmost puncher position, for collision control | STAR |

## Rack properties: tip eject X shift (Vantage)

| Name | Unit | Default | Meaning | On |
|---|---|---|---|---|
| `VStar1000ulXShiftDistance` | 0.1 mm | - | X shift of the 1000 uL channels during tip eject: positive left to right, negative right to left | Vantage |
| `VStar5mlXShiftDistance` | 0.1 mm | - | The same for 5 mL channels | Vantage |
| `VStarMagPipXShiftDistance` | 0.1 mm | - | The same for MagPip channels | Vantage |
