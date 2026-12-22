[
  .systems[] as $sys |
  $sys.systemDevices[] |
  select(.deviceStatus.lastUpdated != null) |
  {
    deviceId: .deviceId,
    deviceType: .deviceType,
    systemId: $sys.systemId,
    powerInWatts: .deviceStatus.powerInWatts,
    voltage: .deviceStatus.voltage,
    lifeTimeEnergyInWh: .deviceStatus.lifeTimeEnergyInWh,
    temperatureInCelsius: .deviceStatus.temperatureInCelsius,
    stateName: .deviceStatus.stateName,
    stateCategory: .deviceStatus.stateCategory,
    soc: .deviceStatus.soc,
    date: .deviceStatus.lastUpdated
  }
]
