// All patterns live in object space. The ridges, glints and grain stick to
// the glass as the camera orbits. No animated noise or idle render loop.
const vertexShader = /* glsl */ `
  varying vec3 local, eye, n, tint;
  varying vec2 st;
  void main(){
    local = position;
    st = uv;
    mat4 mv = modelViewMatrix;
    tint = vec3(1.);
    #ifdef USE_INSTANCING
      mv *= instanceMatrix;
    #endif
    #ifdef USE_INSTANCING_COLOR
      tint = instanceColor;
    #endif
    n = transpose(inverse(mat3(mv))) * normal;
    eye = -(mv * vec4(position, 1.)).xyz;
    gl_Position = projectionMatrix * vec4(-eye, 1.);
  }
`

const optics = /* glsl */ `
  varying vec3 local, eye, n, tint;
  varying vec2 st;
  float grain(vec2 p){
    vec3 q = fract(p.xyx * vec3(.1031,.1030,.0973));
    q += dot(q,q.yzx + 33.33);
    return fract((q.x+q.y)*q.z);
  }
  float beam(float x){return 1./(1.+x*x);}
  float stipple(vec2 p){
    float intensity = grain(floor(p));
    return pow(intensity,7.)*beam(length(fract(p)-.5)*3.);
  }
  const vec3 blue = vec3(.075,.35,1.);
  const vec3 ice = vec3(.42,.89,1.);
  const vec3 pearl = vec3(.92,.97,1.);
  const vec3 ember = vec3(1.,.32,.055);
  vec3 glints(vec3 r){
    float a = max(0.,dot(r, normalize(vec3(-.48,.68,.55))));
    float b = max(0.,dot(r, normalize(vec3(.7,.2,.58))));
    return pearl * (pow(a,16.)*.5 + pow(a,150.)*2.) + ice * pow(b,55.);
  }
`

// The shader palette is in display space, including the additive spill.
export const membrane = {
  vertexShader,
  fragmentShader: optics + /* glsl */ `
    void main(){
      vec3 v = normalize(eye), normal = normalize(n);
      float edge = pow(max(0.,1.-abs(dot(normal,v))), 2.);
      vec3 r = reflect(-v,normal);
      float a = atan(local.y,local.x), d = length(local.xy), z = local.z;
      float wave = sin(5.*a+z*8.) + .5*cos(13.*a-z*13.) + .21*sin(27.*a+z*27.);
      float crest = .58+.25*sin(3.*a)+.17*sin(7.*a+wave);
      float rib = sin(65.*a+wave*2.+z*14.);
      float wet = smoothstep(.58,.92,d);
      float lip = beam((z-.32)*46.);
      float fold = st.y*92.+wave*1.8;
      float line = pow(.5+.5*cos(fold), 8.);
      float shine = beam(8.*(r.y-.35+.13*wave)) + .42*beam(14.*(r.x+.6));
      vec3 c = vec3(.012,.033,.095) + blue*(.12*d+.07*sin(19.*d+wave*d));
      c += wet * (blue*(.17+.18*rib)*crest + ice*line*(.1+.44*crest));
      c += wet * ((ice*.7+blue*.3)*edge*.75 + glints(r) + pearl*shine*.68);
      c += lip * (blue*.35 + ice*crest*.75 + pearl*max(0.,rib)*.16);
      #ifdef FINE
        float fleck = stipple(vec2(a*101.,st.y*144.));
        c += wet * ice * fleck*(.53+crest*1.3);
        float caustic = sin(local.x*23.+wave*d)+cos(local.y*27.-wave*d);
        c += blue * beam(5.*caustic)*.17*(1.-wet);
        c += ice * beam(12.*caustic)*fleck*.34*(1.-wet);
      #endif
      c += wet * vec3(.11,.015,.23) * (1.-crest);
      c *= tint.r * (.48+.39*crest);
      c += tint.r * tint.b * wet * vec3(.51,.17,.012) * (.3+.5*wave*wave);
      c += tint.g * lip * vec3(1.,.65,.16);
      gl_FragColor = vec4(c,1.);
    }
  `,
}

export const spill = {
  vertexShader,
  fragmentShader: optics + /* glsl */ `
    void main(){
      float d = length(local.xy);
      float halo = beam((d-1.)*3.) + .47*beam(d-1.);
      float a = atan(local.y,local.x);
      float ray = .5+.5*sin(11.*a+d*3.+sin(4.*a)*3.);
      float grit = grain(floor(local.xy*89.));
      vec3 light = mix(blue,ember,max(tint.g,.42*tint.b));
      float falloff = 1.-smoothstep(1.1,2.9,d);
      float mist = .095+.14*ray+.12*pow(grit,6.);
      float ripple = d-1.07-.09*sin(5.*a+d*2.)-.07*sin(11.*a);
      float arc = beam(25.*ripple);
      float silk = pow(.5+.5*cos(ripple*99.+sin(17.*a+d*3.)),6.);
      vec2 speck = local.xy*42.;
      float dust = grain(floor(speck));
      float sparkle = pow(dust,44.) * beam(length(fract(speck)-.5)*4.);
      vec3 caustics = light*(mist+arc*(.1+grit*.12)) + ice*(.13*silk*ray+sparkle*.97);
      gl_FragColor = vec4(caustics*falloff*tint.r*halo,1.);
    }
  `,
}

export const conduit = {
  vertexShader,
  fragmentShader: optics + /* glsl */ `
    void main(){
      vec3 v = normalize(eye), normal = normalize(n);
      float edge = 1.-abs(dot(normal,v));
      float twist = st.y*6.283185 + .58*sin(st.x*5.);
      float strand = pow(.5+.5*cos(twist*18.+sin(twist*7.+st.x*8.)),5.);
      float core = pow(.5+.5*cos(twist*4.),4.);
      float fleck = stipple(st*vec2(108.,96.));
      vec3 c = blue*(.16+.22*core)+ice*(edge*.6+.45*strand);
      c += glints(reflect(-v,normal))*.7 + pearl*strand*core + ice*fleck*1.3;
      c *= .3+.7*smoothstep(.0,.22,min(st.x,1.-st.x));
      gl_FragColor = vec4(c,1.);
    }
  `,
}

export const cell = {
  vertexShader,
  fragmentShader: optics + /* glsl */ `
    void main(){
      vec3 v = normalize(eye), normal = normalize(n);
      float edge = pow(max(0.,1.-abs(dot(normal,v))),1.6);
      vec3 r = reflect(-v,normal);
      float crescent = beam((r.y+.7-.22*r.x)*9.)*max(0.,-normal.y);
      vec3 c = vec3(.015,.033,.085)+blue*(.15+.12*r.y)+ice*edge*.88;
      c += glints(r)*vec3(.93,.93,1.) + ice*.52*crescent;
      c += ice*.63*beam((r.x+.73+.21*r.y)*13.)*max(0.,normal.y);
      c += blue*.28*stipple(st*vec2(55.,29.));
      gl_FragColor = vec4(c,1.);
    }
  `,
}

export const shadow = {
  vertexShader,
  fragmentShader: /* glsl */ `
    varying vec2 st;
    void main(){
      gl_FragColor = vec4(.0,.01,.035,.8*(1.-smoothstep(.05,.5,length(st-.5))));
    }
  `,
}

export const shell = {
  vertexShader,
  fragmentShader: optics + /* glsl */ `
    void main(){
      vec3 v = normalize(eye), normal = normalize(n);
      float seam = local.x*142.+.4;
      float band = smoothstep(.8,.98,cos(seam));
      float silk = .58+.43*normal.y+.095*sin(seam);
      vec3 c = mix(pearl*silk,vec3(.02,.06,.16),band);
      c += glints(reflect(-v,normal)) + ice*pow(max(0.,1.-dot(v,normal)),2.);
      c += blue*beam((normal.y+.48)*6.)*.4 + ember*.32*max(0.,-normal.y);
      #ifdef SELECTED
        c += ice*.55 + pearl*band;
      #endif
      gl_FragColor = vec4(c,1.);
    }
  `,
}

// A camera-facing halo on the same instance as each touched file.
export const bloom = {
  vertexShader: /* glsl */ `
    varying vec2 p;
    varying vec3 light;
    void main(){
      light = instanceColor;
      p = position.xy*2.;
      vec4 center = modelViewMatrix*instanceMatrix[3];
      center.xyz += vec3(p*3.8,.51)*length(instanceMatrix[0].xyz);
      gl_Position = projectionMatrix*center;
    }
  `,
  fragmentShader: /* glsl */ `
    varying vec2 p;
    varying vec3 light;
    void main(){
      float d = length(p);
      float glow = max(0.,1./(1.+60.*d*d)-.017);
      glow += .09*exp(-abs(p.y)*80.)*pow(max(0.,1.-d),3.);
      gl_FragColor = vec4(light*glow,1.);
    }
  `,
}
