import pandas as pd
from uafgi.util import make
from akramms import config,d_mesonet

year0 = 1940
year1 = 2023
ifname = config.HARNESS / f'data/fischer/AKCLIMATE/AKCLIMATE_{year0}_{year1}.pik.gz'
ofname = config.HARNESS / f'data/fischer/AKCLIMATE/AKCLIMATE_{year0}_{year1}_max3.pik.gz'

def main0():
    df = d_mesonet.get(1940, 2023)
    print(df)
    print(ifname)
    df.to_pickle(ifname)

def main():
    df0 = pd.read_pickle(ifname)
    df0['snow'] = df0.snow.astype(float)
    df0['highc'] = df0.highc.astype(float)
    df0['lowc'] = df0.lowc.astype(float)
    df0['precipmm'] = df0.precipmm.astype(float)

    dfg = df0.groupby(['station', 'station_name', 'lat', 'lon'])
    print(len(dfg))

    rows = list()
    for (station,station_name,lat,lon),df in dfg:
        df['rho'] = 1000. * df.precipmm / (df.snow * 25.4)    # [kg m-3]
        df = df.fillna({'snow': 0})
#        print(list(df.snow))
#        print(df[(df.snow > 0) & (df.highc < 0)])
#        rolling_3d = df['snow'].rolling(window=3).sum()

        df = df[df.date.notna()]
        if len(df) == 0:
            continue
#        nat_rows = df[df['date'].isna()]
#        if len(nat_rows) > 0:
#            print('-------------------- NAT')
#            print(nat_rows)


        df['rolling_3d_sum'] = df.rolling('3D', on='date')['snow'].sum()
#        print(df[df.rolling_3d_sum > 0])
        df = df.reset_index(drop=True)
#        print(df)
        ix = df.rolling_3d_sum.idxmax()
        print('ix = ', ix)
        df3 = df.iloc[ix-2:ix+1]
        if len(df3) < 3:
            continue
        print(df3)
        sums = df3[['precipmm', 'snow']].sum()

        snow3 = sums.snow * .0254    # Snow depth [m3 m-2]
        rho = sums.precipmm / snow3    # [kg m-2] / [m3 m-2] = [kg m-3]

        highc = df3.highc.max()
        lowc = df3.lowc.min()
        date = df3.iloc[2].date


#        max_3day_sum = rolling_3d.max()
#        end_date = rolling_3d.idxmax()
#        print(f'--------- {station}:  depth={snow3}  [m]  amount={sums.precipmm} [kg m-2]   rho={rho}')
        rows.append((station, station_name, lat, lon, highc, lowc, snow3, sums.precipmm, date, rho))

    df = pd.DataFrame(rows, columns=['station', 'station_name', 'lat', 'lon', 'highc', 'lowc', 'snow_depth_m', 'snow_amount_kgm2', 'date', 'rho_kgm3'])
    df = df.sort_values(by='snow_depth_m')
    df = df[df.snow_depth_m > 0]
    df = df[df.snow_amount_kgm2 > 0]
    df = df[df.rho_kgm3 >= 30]
    df = df[df.rho_kgm3 < 150]
    df = df[df.snow_depth_m > 0.5]
#    df = df.sort_values(by='rho_kgm3')
    print(df)


    df.to_pickle(ofname)

#    for station,df in dfg:
#        print(station)

#    print(df)


main()
