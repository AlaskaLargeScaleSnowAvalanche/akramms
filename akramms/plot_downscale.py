import pathlib,os
import random
import statistics
import numpy as np
import shapely
from osgeo import gdal
import matplotlib.pyplot as plt
import matplotlib.collections
import matplotlib.colors
from akramms import d_ifsar,akfigs

import akramms.experiment.aksc5c as expmod
#import akramms.experiment.aksc5cfut4 as expmod
from akramms import downscale_snow,config
from uafgi.util import wrfutil,cartopyutil,cptutil,gdalutil,gisutil,make

import pandas as pd



from akramms import downscale_snow


def _len(xs,ys):
    dx = xs[1] - xs[0]
    dy = ys[1] - ys[0]
    return np.sqrt(dx*dx + dy*dy)

# -----------------------------------------------------------------------
def plot_curve_errors(ax, cmap, geo_nc, agg3_fname, snowmean, relative=True):
    """Adds the 4km mismatch line segments to a plot"""

    _downscale_objective_fname = downscale_snow.downscale_objective_fname(agg3_fname)
    _lapse_curve_ifname = downscale_snow.lapse_curve_fname(agg3_fname)
    ofname = downscale_snow.eval_plot_fname(agg3_fname)

    if True:
        gridW = wrfutil.wrf_info(geo_nc)

        obj = downscale_snow.Objective(geo_nc, _downscale_objective_fname)
        lapse_curve_df = pd.read_pickle(_lapse_curve_ifname)
        ds_fn = downscale_snow.CurveDownscale(geo_nc, agg3_fname, lapse_curve_df)
        weights, mses = obj.evaluate(ds_fn)
        snowmean_inv2 = 1 / (snowmean*snowmean)

#        df = lapse_curve_df.copy()
        df = obj.df.copy()
        print(df)
        print(mses)
        df['mse'] = mses
        min_mse = df.mse.min()
        max_mse = df.mse.max()
        print('MSE range ', min_mse, max_mse)

        segments = list()
        mses = list()
        for ix,tup in enumerate(df.itertuples(index=False)):
            xs, ys = tup.segment
            if tup.mse >= 500:
                segments.append(((xs[0], ys[0]), (xs[1], ys[1])))
                mses.append(tup.mse * snowmean_inv2)


        gridW_crs = cartopyutil.crs(gridW.wkt)
        lc = matplotlib.collections.LineCollection(
            segments, cmap=cmap, transform=gridW_crs, linewidths=0.1,
            norm=matplotlib.colors.Normalize(vmin=0, vmax=2))
        lc.set_array(mses)
        # ---------------------------------

        ax.add_collection(lc)


    return lc


# ------------------------------------------
def start_plot(map_crs, map_extent):
    fig,ax = plt.subplots(
        nrows=1,ncols=1,
        subplot_kw={'projection': map_crs},
        figsize=(4,3))
#        figsize=(8.5,3.5))

    print('map_extent is ', map_extent)
    ax.set_extent(map_extent.xxyy, map_crs)
    return fig, ax
# --------------------------------------------
def finish_plot(fig, ax, ofname):
    ofname = pathlib.Path(ofname)
    ax.coastlines(resolution='50m', color='grey', linewidth=0.5)

#    akfigs.plot_cities(ax, 'scalaska',
#        text_kwargs=dict(
#            fontdict = {'size': 7, 'color': 'black', 'fontweight': 'bold'}),
#        marker_kwargs=dict(
#            marker='*', markersize=2, color='black', alpha=0.9))

    # Add graticules
    if True:
        gl = ax.gridlines(draw_labels=True,
              linewidth=0.3, color='grey', alpha=0.5, x_inline=False, y_inline=False, dms=False, linestyle='-')
        gl.xlabel_style = {'size': 9}
        gl.ylabel_style = {'size': 9}
        gl.ylabels_bottom = False



    os.makedirs(ofname.parents[0], exist_ok=True)
    with akfigs.TrimmedPdf(ofname) as tname:
        print('Saving to ', tname)
        fig.savefig(tname, dpi=300, bbox_inches='tight', pad_inches=0.5)   # Hi-res version; add margin so text is not cut off
    plt.close()
# --------------------------------------------

def r_plot_downerr(geo_nc, agg3_fname):
    snowmeans_pik_gz = config.HARNESS / 'outputs' / 'lapse' / f'snowmeans_full.pik.gz'
    ifname = downscale_snow.lapse_curve_fname(agg3_fname)
    outputs = downscale_snow.downerr_fnames(agg3_fname)    # main, cbar
  

    def action(tdir):

#        snowmeans_df = pd.read_pickle(snowmeans_pik_gz)
#        name = agg3_fname.parts[-1][:-4]
#        snowmean = snowmeans_df[snowmeans_df.name == name].iloc[0].snowmean

        gridW = wrfutil.wrf_info(geo_nc)
        gridW_crs = cartopyutil.crs(gridW.wkt)
        print('gridW_crs ', gridW_crs)

        # Set up map to show South Central Alaska
        map_crs = akfigs.map_crs()
        map_extent = akfigs.allalaska_map_extent



        fig,ax = start_plot(map_crs, map_extent)

        # Plot the errors
        cpt_name = config.HARNESS / 'akramms/figanc' / 'palettes/WhiteBlueGreenYellowRed.cpt'
        cmap,_,_ = cptutil.read_cpt(cpt_name)
    #    cmap = 'viridis'
        cmap = cptutil.discrete_cmap(10, cmap)
        # Snowmean was to try to normalize a bit.  Just plot raw unnormalized, i.e. snowmean=1
        lcerrs = plot_curve_errors(ax, cmap, geo_nc, agg3_fname, 1.0)
#        lcerrs = plot_curve_errors(ax, cmap, geo_nc, agg3_fname, snowmean)

        finish_plot(fig, ax, outputs[0])


        # ---------- The colorbar
        fig,axs = plt.subplots(
            nrows=1,ncols=1,
            figsize=(8.5,3.5))
        cbar_ax = axs
        cbar = fig.colorbar(lcerrs, ax=cbar_ax)#, ticks=[0,250,500,750])
    #    cbar.ax.set_yticklabels(['0 kg/m^2', '250', '500', '750'])
        cbar.ax.tick_params(labelsize=12)
        cbar_ax.remove()   # https://stackoverflow.com/questions/40813148/save-colorbar-for-scatter-plot-separately

#        ofname = dir / 'curve_errors_cbar.pdf'
        with akfigs.TrimmedPdf(outputs[1]) as tname:
            fig.savefig(tname, bbox_inches='tight', pad_inches=0.5, dpi=200)   # Hi-res version; add margin so text is not cut off


#    return make.Rule(action, [ifname, snowmeans_pik_gz], outputs)
    return make.Rule(action, [ifname], outputs)
